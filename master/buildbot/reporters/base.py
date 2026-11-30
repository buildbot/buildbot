# This file is part of Buildbot.  Buildbot is free software: you can
# redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE.  See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright Buildbot Team Members

from __future__ import annotations

import abc
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar

from twisted.internet import defer
from twisted.python import log

from buildbot import config
from buildbot import util
from buildbot.reporters import utils
from buildbot.util import deferwaiter
from buildbot.util import service
from buildbot.util import tuplematch

if TYPE_CHECKING:
    from collections.abc import Sequence

    from buildbot.interfaces import IReportGenerator
    from buildbot.master import BuildMaster
    from buildbot.mq.base import QueueRef
    from buildbot.reporters.utils import Report
    from buildbot.util.twisted import InlineCallbacksType

ENCODING = 'utf-8'


class ReporterBase(service.BuildbotService):
    name: str | None = None
    __meta__ = abc.ABCMeta

    compare_attrs: ClassVar[Sequence[str]] = ['generators']

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.generators: list[IReportGenerator] | None = None
        self._event_consumers: dict[tuple[str, ...], QueueRef] = {}
        self._pending_got_event_calls: dict[tuple[str, Any], defer.Deferred[None]] = {}
        self._active_reports = deferwaiter.DeferWaiter[None]()
        self._reconfig_done: util.Notifier[None] | None = None

    def checkConfig(self, generators: list[IReportGenerator]) -> None:  # type: ignore[override]
        if not isinstance(generators, list):
            config.error(f'{self.__class__.__name__}: generators argument must be a list')
            generators = []

        for g in generators:
            g.check()

        if self.name is None:
            self.name = self.__class__.__name__
            for g in generators:
                self.name += "_" + g.generate_name()

    @defer.inlineCallbacks
    def reconfigServiceWithSibling(self, sibling: Any) -> InlineCallbacksType[Any]:
        if self.configured and util.ComparableMixin.isEquivalent(sibling, self):
            return None

        # Keep subscriptions live while pausing dispatch, including during
        # configuration of the subclass after it calls reconfigService().
        reconfig_done: util.Notifier[None] = util.Notifier()
        self._reconfig_done = reconfig_done
        try:
            # Drain only reports that have already started, before their
            # generators or delivery settings can change.
            if self._active_reports.has_waited():
                log.msg("Waiting for in-flight reporter events before reconfiguring")
            yield self._active_reports.wait()
            return (yield super().reconfigServiceWithSibling(sibling))
        finally:
            self._reconfig_done = None
            reconfig_done.notify(None)

    @defer.inlineCallbacks
    def reconfigService(  # type: ignore[override]
        self, generators: list[IReportGenerator]
    ) -> InlineCallbacksType[None]:
        self.generators = generators

        wanted_event_keys = set()
        for g in self.generators:
            wanted_event_keys.update(g.wanted_event_keys)

        # Remove consumers for keys that are no longer wanted
        for key in list(self._event_consumers.keys()):
            if key not in wanted_event_keys:
                yield self._event_consumers[key].stopConsuming()
                del self._event_consumers[key]

        # Add consumers for new keys
        for key in sorted(list(wanted_event_keys)):
            if key not in self._event_consumers:
                self._event_consumers[key] = yield self.master.mq.startConsuming(
                    self._got_event, key
                )

    @defer.inlineCallbacks
    def stopService(self) -> InlineCallbacksType[None]:
        for consumer in self._event_consumers.values():
            yield consumer.stopConsuming()
        self._event_consumers = {}

        yield from list(self._pending_got_event_calls.values())
        self._pending_got_event_calls = {}

        yield super().stopService()

    def _does_generator_want_key(self, generator: IReportGenerator, key: tuple[str, ...]) -> bool:
        for filter in generator.wanted_event_keys:
            if tuplematch.matchTuple(key, filter):
                return True
        return False

    def _get_chain_key_for_event(
        self, key: tuple[str, ...], msg: dict[str, Any]
    ) -> tuple[str, Any] | None:
        if key[0] in ["builds", "buildrequests"]:
            return ("buildrequestid", msg["buildrequestid"])
        return None

    @defer.inlineCallbacks
    def _got_event(self, key: tuple[str, ...], msg: dict[str, Any]) -> InlineCallbacksType[None]:
        chain_key = self._get_chain_key_for_event(key, msg)
        pending_call = None
        if chain_key is not None:
            d: defer.Deferred[None] = defer.Deferred()
            pending_call = self._pending_got_event_calls.get(chain_key)
            self._pending_got_event_calls[chain_key] = d

        try:
            # Reserve a place in the chain even for events that arrive during
            # reconfiguration so each build request keeps its notification order.
            if pending_call is not None:
                yield pending_call
            while self._reconfig_done is not None:
                yield self._reconfig_done.wait()

            active: defer.Deferred[None] = self._active_reports.add(defer.Deferred())
            try:
                yield self._generate_and_send_reports(key, msg)
            finally:
                active.callback(None)
        except Exception as e:
            log.err(e, 'Got exception when handling reporter events')
        finally:
            if chain_key is not None:
                if self._pending_got_event_calls.get(chain_key) == d:
                    del self._pending_got_event_calls[chain_key]
                d.callback(None)  # This event is now fully handled

    @defer.inlineCallbacks
    def _generate_and_send_reports(
        self, key: tuple[str, ...], msg: dict[str, Any]
    ) -> InlineCallbacksType[None]:
        reports: list[Report] = []
        assert self.generators is not None
        for g in self.generators:
            if self._does_generator_want_key(g, key):
                try:
                    # msg is shared by every generator and reporter: keep fetched details local
                    report = yield g.generate(self.master, self, key, dict(msg))
                    if report is not None:
                        reports.append(report)
                except Exception as e:
                    log.err(
                        e,
                        f"Got exception when handling reporter events: key: {key} generator: {g}",
                    )

        if reports:
            yield self.sendMessage(reports)

    def getResponsibleUsersForBuild(
        self, master: BuildMaster, buildid: int
    ) -> defer.Deferred[list[str]]:
        # Use library method but subclassers may want to override that
        return utils.getResponsibleUsersForBuild(master, buildid)

    @abc.abstractmethod
    def sendMessage(self, reports: list[Report]) -> Any:
        pass
