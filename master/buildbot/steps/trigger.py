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

from typing import TYPE_CHECKING
from typing import Any
from typing import TypedDict

from twisted.internet import defer
from twisted.python import log

from buildbot import config
from buildbot.interfaces import IRenderable
from buildbot.interfaces import ITriggerableScheduler
from buildbot.process.buildstep import CANCELLED
from buildbot.process.buildstep import EXCEPTION
from buildbot.process.buildstep import FAILURE
from buildbot.process.buildstep import SUCCESS
from buildbot.process.buildstep import BuildStep
from buildbot.process.properties import Properties
from buildbot.process.properties import Property
from buildbot.process.results import ALL_RESULTS
from buildbot.process.results import statusToString
from buildbot.process.results import worst_status
from buildbot.reporters.utils import getURLForBuild
from buildbot.reporters.utils import getURLForBuildrequest
from buildbot.util.twisted import any_to_async
from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from collections.abc import Iterable

    from twisted.internet.interfaces import IDelayedCall
    from twisted.python.failure import Failure
    from typing_extensions import NotRequired

    from buildbot.interfaces import IMaybeRenderableType
    from buildbot.util.twisted import InlineCallbacksType


class _SchedulerAndProperties(TypedDict):
    sched_name: str
    props_to_set: dict[str, Any]
    unimportant: NotRequired[bool]


class Trigger(BuildStep):
    name = "trigger"

    renderables = [
        'alwaysUseLatest',
        'parent_relationship',
        'schedulerNames',
        'set_properties',
        'sourceStamps',
        'updateSourceStamp',
        'waitForFinish',
        'waitForWorkerTimeout',
    ]

    flunkOnFailure = True

    def __init__(
        self,
        schedulerNames: list[str] | None = None,
        sourceStamp: dict[str, Any] | None = None,
        sourceStamps: list[dict[str, Any]] | None = None,
        updateSourceStamp: IMaybeRenderableType[bool] | None = None,
        alwaysUseLatest: IMaybeRenderableType[bool] = False,
        waitForFinish: bool = False,
        set_properties: dict[str, Any] | None = None,
        copy_properties: list[str] | None = None,
        parent_relationship: str = "Triggered from",
        unimportantSchedulerNames: list[str] | None = None,
        waitForWorkerTimeout: IMaybeRenderableType[int | float | None] | None = None,
        **kwargs: Any,
    ) -> None:
        if schedulerNames is None:
            schedulerNames = []
        if unimportantSchedulerNames is None:
            unimportantSchedulerNames = []
        if not schedulerNames:
            config.error("You must specify a scheduler to trigger")
        if (sourceStamp or sourceStamps) and (updateSourceStamp is not None):
            config.error("You can't specify both sourceStamps and updateSourceStamp")
        if (sourceStamp or sourceStamps) and alwaysUseLatest:
            config.error("You can't specify both sourceStamps and alwaysUseLatest")
        if alwaysUseLatest and (updateSourceStamp is not None):
            config.error("You can't specify both alwaysUseLatest and updateSourceStamp")

        has_renderable = any(
            IRenderable.providedBy(name) for name in [*schedulerNames, *unimportantSchedulerNames]
        )
        if not has_renderable and not set(unimportantSchedulerNames).issubset(schedulerNames):
            config.error("unimportantSchedulerNames must be a subset of schedulerNames")
        if waitForWorkerTimeout is not None and not IRenderable.providedBy(waitForWorkerTimeout):
            if (
                isinstance(waitForWorkerTimeout, bool)
                or not isinstance(waitForWorkerTimeout, (int, float))
                or waitForWorkerTimeout <= 0
            ):
                config.error("waitForWorkerTimeout must be a positive number or None")

        self.schedulerNames = schedulerNames
        self.unimportantSchedulerNames = unimportantSchedulerNames
        self.sourceStamps = [*(sourceStamps or []), *([sourceStamp] if sourceStamp else [])]
        if updateSourceStamp is not None:
            self.updateSourceStamp = updateSourceStamp
        else:
            self.updateSourceStamp = not (alwaysUseLatest or self.sourceStamps)
        self.alwaysUseLatest = alwaysUseLatest
        self.waitForFinish = waitForFinish
        self.waitForWorkerTimeout = waitForWorkerTimeout

        self.set_properties = {
            **(set_properties or {}),
            **{name: Property(name) for name in copy_properties or []},
        }
        self.parent_relationship = parent_relationship
        self.brids: list[int] = []
        self.triggeredNames: list[str] = []
        self.waitForFinishDeferred: defer.Deferred[list[tuple[bool, Any]]] | None = None
        self._wait_for_worker_timer: IDelayedCall | None = None
        self._timed_out_brids: set[int] = set()
        self._result_list: list[int | None] = []
        super().__init__(**kwargs)

    def _cancel_wait_for_worker_timer(self) -> None:
        if self._wait_for_worker_timer is not None and self._wait_for_worker_timer.active():
            self._wait_for_worker_timer.cancel()
        self._wait_for_worker_timer = None

    def _on_wait_for_worker_timeout(self) -> None:
        self._wait_for_worker_timer = None
        if self.stopped:
            return
        d = self._handle_wait_for_worker_timeout()
        d.addErrback(log.err, 'while handling waitForWorkerTimeout in Trigger step:')

    @defer.inlineCallbacks
    def _handle_wait_for_worker_timeout(self) -> InlineCallbacksType[None]:
        brids_to_cancel: list[int] = []
        for brid in self.brids:
            br = yield self.master.db.buildrequests.getBuildRequest(brid)  # type: ignore[union-attr]
            if br is None or br.complete or br.claimed:
                continue
            builds = yield self.master.db.builds.getBuilds(buildrequestid=brid)  # type: ignore[union-attr]
            if builds:
                continue
            brids_to_cancel.append(brid)

        if not brids_to_cancel or self.stopped:
            return

        self._timed_out_brids.update(brids_to_cancel)
        yield self.addCompleteLog(
            'wait_for_worker_timeout',
            f"Triggered buildrequest(s) {brids_to_cancel} timed out waiting for a worker "
            f"after {self.waitForWorkerTimeout}s\n",
        )
        if self.stopped:
            return

        reason = f'triggered buildrequest timed out waiting for a worker after {self.waitForWorkerTimeout}s'
        for brid in brids_to_cancel:
            self.master.data.control(  # type: ignore[union-attr]
                "cancel",
                {'reason': reason},
                ("buildrequests", brid),
            )

    def interrupt(self, reason: str | Failure) -> defer.Deferred[None]:
        d = super().interrupt(reason)
        self._cancel_wait_for_worker_timer()
        self._cancel_buildrequests(self.brids)
        # if we are interrupted because of a connection lost, we interrupt synchronously
        if self.build.conn is None and self.waitForFinishDeferred is not None:  # type: ignore[union-attr]
            self.waitForFinishDeferred.cancel()
        return d

    def _cancel_buildrequests(self, brids: Iterable[int]) -> None:
        # We cancel the buildrequests, as the data api handles
        # both cases:
        # - build started: stop is sent,
        # - build not created yet: related buildrequests are set to CANCELLED.
        # Note that there is an identified race condition though (more details
        # are available at buildbot.data.buildrequests).
        for brid in brids:
            self.master.data.control(  # type: ignore[union-attr]
                "cancel", {'reason': 'parent build was interrupted'}, ("buildrequests", brid)
            )

    # Create the properties that are used for the trigger
    def createTriggerProperties(self, properties: dict[str, Any]) -> Properties:
        # make a new properties object from a dict rendered by the old
        # properties object
        trigger_properties = Properties()
        trigger_properties.update(properties, "Trigger")
        return trigger_properties

    def getSchedulerByName(self, name: str) -> ITriggerableScheduler:
        # we use the fact that scheduler_manager is a multiservice, with schedulers as childs
        # this allow to quickly find schedulers instance by name
        schedulers = self.master.scheduler_manager.namedServices  # type: ignore[union-attr]
        if name not in schedulers:
            raise ValueError(f"unknown triggered scheduler: {name!r}")
        sch = schedulers[name]
        if not ITriggerableScheduler.providedBy(sch):
            raise ValueError(f"triggered scheduler is not ITriggerableScheduler: {name!r}")
        return sch

    # This customization endpoint allows users to dynamically select which
    # scheduler and properties to trigger
    def getSchedulersAndProperties(self) -> list[_SchedulerAndProperties]:
        return [
            {
                'sched_name': sched,
                'props_to_set': self.set_properties,
                'unimportant': sched in self.unimportantSchedulerNames,
            }
            for sched in self.schedulerNames
        ]

    def prepareSourcestampListForTrigger(self) -> list[dict[str, Any]]:
        if self.sourceStamps:
            codebases = {ss.get('codebase', '') for ss in self.sourceStamps}
            assert len(codebases) == len(self.sourceStamps), "codebase specified multiple times"
            return sorted(self.sourceStamps, key=lambda ss: ss.get('codebase', ''))

        if self.alwaysUseLatest:
            return []

        # start with the sourcestamps from current build
        assert self.build is not None
        sourcestamps = [ss.asDict() for ss in self.build.getAllSourceStamps()]

        # overrule revision in sourcestamps with got revision
        if self.updateSourceStamp:
            got = self.getAllGotRevisions()
            for ss in sourcestamps:
                if ss['codebase'] in got:
                    ss['revision'] = got[ss['codebase']]

        return sorted(sourcestamps, key=lambda ss: ss['codebase'])

    def getAllGotRevisions(self) -> dict[str, str]:
        all_got_revisions = self.getProperty('got_revision', {})
        # For backwards compatibility all_got_revisions is a string if codebases
        # are not used. Convert to the default internal type (dict)
        if not isinstance(all_got_revisions, dict):
            all_got_revisions = {'': all_got_revisions}
        return all_got_revisions

    @defer.inlineCallbacks
    def worstStatus(
        self, overall_results: int, rclist: list[Any], unimportant_brids: list[int]
    ) -> InlineCallbacksType[int]:
        for was_cb, results in rclist:
            if isinstance(results, tuple):
                results, brids_dict = results

                # brids_dict.values() represents the list of brids kicked by a certain scheduler.
                # We want to ignore the result of ANY brid that was kicked off
                # by an UNimportant scheduler.
                if set(unimportant_brids).issuperset(set(brids_dict.values())):
                    continue

                if results == CANCELLED and self._timed_out_brids.intersection(brids_dict.values()):
                    results = FAILURE

            if not was_cb:
                yield self.addLogWithFailure(results)
                results = EXCEPTION

            overall_results = worst_status(overall_results, results)
        return overall_results

    @defer.inlineCallbacks
    def addBuildUrls(self, rclist: list[Any]) -> InlineCallbacksType[None]:
        brids: dict[Any, Any] = {}
        for was_cb, results in rclist:
            if isinstance(results, tuple):
                results, brids = results
            builderNames: dict[Any, Any] = {}
            if was_cb:  # errors were already logged in worstStatus
                for builderid, br in brids.items():
                    builds = yield self.master.db.builds.getBuilds(buildrequestid=br)  # type: ignore[union-attr]
                    for build in builds:
                        builderid = build.builderid
                        # When virtual builders are used, the builderid used for triggering
                        # is not the same as the one that the build actually got
                        if builderid not in builderNames:
                            builderDict = yield self.master.data.get(("builders", builderid))  # type: ignore[union-attr]
                            builderNames[builderid] = builderDict["name"]
                        num = build.number
                        url = getURLForBuild(self.master, builderid, num)  # type: ignore[arg-type]
                        yield self.addURL(
                            f'{statusToString(build.results)}: {builderNames[builderid]} #{num}',
                            url,
                        )

    async def _add_results(self, brid: int) -> None:
        assert self.master is not None
        db = self.master.db

        async def is_complete() -> bool:
            buildrequest = await db.buildrequests.getBuildRequest(brid)
            assert buildrequest is not None
            return buildrequest.complete

        await self.master.mq.waitUntilEvent(('buildrequests', str(brid), 'complete'), is_complete)
        for build in await db.builds.getBuilds(buildrequestid=brid):
            self._result_list.append(build.results)
        self.updateSummary()

    @async_to_deferred
    async def run(self) -> int:
        assert self.master is not None
        assert self.build is not None

        entries = [
            # Old-style back compatibility: tuples are always important
            entry if isinstance(entry, dict) else {'sched_name': entry[0], 'props_to_set': entry[1]}
            for entry in await any_to_async(self.getSchedulersAndProperties())
        ]
        # resolve everything before triggering, as this can result in errors
        triggers = [
            (
                self.getSchedulerByName(entry['sched_name']),
                self.createTriggerProperties(entry['props_to_set']),
                entry.get('unimportant', False),
            )
            for entry in entries
        ]
        if self.waitForFinish and self.waitForWorkerTimeout is not None:
            if (
                isinstance(self.waitForWorkerTimeout, bool)
                or not isinstance(self.waitForWorkerTimeout, (int, float))
                or self.waitForWorkerTimeout <= 0
            ):
                raise ValueError("waitForWorkerTimeout must be a positive number or None")
        ss_for_trigger = self.prepareSourcestampListForTrigger()
        # Transmit the maximum priority of the buildrequest of this build to the
        # triggered buildrequests
        priority = max(r.priority for r in self.build.requests)

        results = SUCCESS
        waits: list[defer.Deferred[Any]] = []
        triggered_names: list[str] = []
        unimportant_brids: list[int] = []
        for sch, props_to_set, unimportant in triggers:
            if self.stopped:
                break
            ids_deferred, results_deferred = sch.trigger(
                waited_for=self.waitForFinish,
                sourcestamps=ss_for_trigger,
                set_props=props_to_set,
                parent_buildid=self.build.buildid,
                parent_relationship=self.parent_relationship,
                priority=priority,
            )
            # we are not in a hurry of starting all in parallel and managing
            # the deferred lists, just let the db writes be serial.
            try:
                _, brids = await ids_deferred
            except Exception as e:
                # results_deferred never fires in this case
                await self.addLogWithException(e)
                results = EXCEPTION
                continue
            triggered_names.append(sch.name)
            if unimportant:
                unimportant_brids.extend(brids.values())
            self.brids.extend(brids.values())
            if self.stopped:
                # interrupt() did not know about these buildrequests yet
                self._cancel_buildrequests(brids.values())
            for brid in brids.values():
                # put the url to the brids, so that we can have the status from
                # the beginning
                await self.addURL(f"{sch.name} #{brid}", getURLForBuildrequest(self.master, brid))
                # not awaited since we let this happen as the builds complete
                defer.ensureDeferred(self._add_results(brid))
            waits.append(results_deferred)
        self.triggeredNames = triggered_names

        if self.stopped or not self.waitForFinish:
            for d in waits:
                d.addErrback(log.err, '(ignored) while invoking Triggerable schedulers:')
            return CANCELLED if self.stopped else results

        if self.waitForWorkerTimeout is not None and self.brids:
            self._wait_for_worker_timer = self.master.reactor.callLater(  # type: ignore[union-attr]
                self.waitForWorkerTimeout,
                self._on_wait_for_worker_timeout,
            )
        self.waitForFinishDeferred = defer.DeferredList(waits, consumeErrors=True)
        try:
            outcomes = await self.waitForFinishDeferred
        except defer.CancelledError:
            pass
        finally:
            self._cancel_wait_for_worker_timer()
        if self.stopped:
            return CANCELLED
        await self.addBuildUrls(outcomes)
        return await self.worstStatus(results, outcomes, unimportant_brids)

    def getResultSummary(self) -> dict[str, str]:
        if self.stopped:
            return {'step': 'interrupted'}
        return {'step': self.getCurrentSummary()['step']} if self.triggeredNames else {}

    def getCurrentSummary(self) -> dict[str, str]:
        if not self.triggeredNames:
            return {'step': 'running'}
        counts = [(status, self._result_list.count(status)) for status in ALL_RESULTS]
        summary = ''.join(f", {n} {statusToString(status, n)}" for status, n in counts if n)
        return {'step': f"triggered {', '.join(self.triggeredNames)}{summary}"}
