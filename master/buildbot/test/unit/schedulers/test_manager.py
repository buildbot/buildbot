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
from typing import ClassVar
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.db.schedulers import SchedulerModel
from buildbot.schedulers import base
from buildbot.schedulers import manager
from buildbot.test.util.warnings import assertProducesWarnings
from buildbot.util.twisted import async_to_deferred
from buildbot.warnings import DeprecatedApiWarning

if TYPE_CHECKING:
    from collections.abc import Sequence


class SchedulerManager(unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.next_objectid = 13
        self.objectids: dict[tuple[str, str], int] = {}

        self.master = mock.Mock()
        self.master.master = self.master

        def getObjectId(sched_name: str, class_name: str) -> defer.Deferred[int]:
            k = (sched_name, class_name)
            try:
                rv = self.objectids[k]
            except KeyError:
                rv = self.objectids[k] = self.next_objectid
                self.next_objectid += 1
            return defer.succeed(rv)

        self.master.db.state.getObjectId = getObjectId

        def getScheduler(sched_id: int) -> defer.Deferred[SchedulerModel]:
            return defer.succeed(
                SchedulerModel(
                    id=sched_id,
                    name=f"test-{sched_id}",
                    enabled=True,
                    masterid=None,
                )
            )

        self.master.db.schedulers.getScheduler = getScheduler

        self.new_config = mock.Mock()

        self.sm = manager.SchedulerManager()
        await self.sm.setServiceParent(self.master)
        await self.sm.startService()

    def tearDown(self) -> defer.Deferred[None] | None:  # type: ignore[override]
        if self.sm.running:
            return self.sm.stopService()
        return None

    class Sched(base.BaseScheduler):
        # changing sch.attr should make a scheduler look "updated"
        compare_attrs: ClassVar[Sequence[str]] = ('attr',)
        already_started = False
        reconfig_count = 0

        def startService(self) -> defer.Deferred[None]:  # type: ignore[override]
            assert not self.already_started
            assert self.master is not None
            assert self.objectid is not None
            self.already_started = True
            return super().startService()

        @async_to_deferred
        async def stopService(self) -> None:
            await super().stopService()

            assert self.master is not None
            assert self.objectid is not None

        def __repr__(self) -> str:
            return f"{self.__class__.__name__}(attr={self.attr})"  # type: ignore[attr-defined]

    class ReconfigSched(Sched):
        def reconfigServiceWithSibling(self, sibling: Any) -> defer.Deferred[None]:
            self.reconfig_count += 1
            self.attr = sibling.attr
            return super().reconfigServiceWithSibling(sibling)

    class ReconfigSched2(ReconfigSched):
        pass

    def makeSched(self, cls: type[Sched], name: str, attr: str = 'alpha') -> Sched:
        with assertProducesWarnings(
            DeprecatedApiWarning, message_pattern='.*BaseScheduler has been deprecated.*'
        ):
            sch = cls(name=name, builderNames=['x'], properties={})
        sch.attr = attr  # type: ignore[attr-defined]
        return sch

    # tests

    async def test_reconfigService_add_and_change_and_remove(self) -> None:
        sch1 = self.makeSched(self.ReconfigSched, 'sch1', attr='alpha')
        self.new_config.schedulers = {"sch1": sch1}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(sch1.parent, self.sm)
        self.assertIdentical(sch1.master, self.master)
        self.assertEqual(sch1.reconfig_count, 1)

        sch1_new = self.makeSched(self.ReconfigSched, 'sch1', attr='beta')
        sch2 = self.makeSched(self.ReconfigSched, 'sch2', attr='alpha')
        self.new_config.schedulers = {"sch1": sch1_new, "sch2": sch2}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        # sch1 is still the active scheduler, and has been reconfig'd,
        # and has the correct attribute
        self.assertIdentical(sch1.parent, self.sm)
        self.assertIdentical(sch1.master, self.master)
        self.assertEqual(sch1.attr, 'beta')  # type: ignore[attr-defined]
        self.assertEqual(sch1.reconfig_count, 2)
        self.assertIdentical(sch1_new.parent, None)
        self.assertIdentical(sch1_new.master, None)

        self.assertIdentical(sch2.parent, self.sm)
        self.assertIdentical(sch2.master, self.master)

        self.new_config.schedulers = {}

        self.assertEqual(sch1.running, True)
        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)
        self.assertEqual(sch1.running, False)

    async def test_reconfigService_class_name_change(self) -> None:
        sch1 = self.makeSched(self.ReconfigSched, 'sch1')
        self.new_config.schedulers = {"sch1": sch1}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(sch1.parent, self.sm)
        self.assertIdentical(sch1.master, self.master)
        self.assertEqual(sch1.reconfig_count, 1)

        sch1_new = self.makeSched(self.ReconfigSched2, 'sch1')
        self.new_config.schedulers = {"sch1": sch1_new}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        # sch1 had its class name change, so sch1_new is now the active
        # instance
        self.assertIdentical(sch1_new.parent, self.sm)
        self.assertIdentical(sch1_new.master, self.master)

    async def test_reconfigService_not_reconfigurable(self) -> None:
        sch1 = self.makeSched(self.Sched, 'sch1', attr='beta')
        self.new_config.schedulers = {"sch1": sch1}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(sch1.parent, self.sm)
        self.assertIdentical(sch1.master, self.master)

        sch1_new = self.makeSched(self.Sched, 'sch1', attr='alpha')
        self.new_config.schedulers = {"sch1": sch1_new}

        with assertProducesWarnings(
            DeprecatedApiWarning, message_pattern='.*raising NotImplementedError.*'
        ):
            await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        # sch1 had parameter change but is not reconfigurable, so sch1_new is now the active
        # instance
        self.assertEqual(sch1_new.running, True)
        self.assertEqual(sch1.running, False)
        self.assertIdentical(sch1_new.parent, self.sm)
        self.assertIdentical(sch1_new.master, self.master)

    async def test_reconfigService_not_reconfigurable_no_change(self) -> None:
        sch1 = self.makeSched(self.Sched, 'sch1', attr='beta')
        self.new_config.schedulers = {"sch1": sch1}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(sch1.parent, self.sm)
        self.assertIdentical(sch1.master, self.master)

        sch1_new = self.makeSched(self.Sched, 'sch1', attr='beta')
        self.new_config.schedulers = {"sch1": sch1_new}

        await self.sm.reconfigServiceWithBuildbotConfig(self.new_config)

        # sch1 had its class name change, so sch1_new is now the active
        # instance
        self.assertIdentical(sch1_new.parent, None)
        self.assertEqual(sch1_new.running, False)
        self.assertIdentical(sch1_new.master, None)
        self.assertEqual(sch1.running, True)
