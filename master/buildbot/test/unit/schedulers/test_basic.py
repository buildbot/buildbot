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
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot import config
from buildbot.schedulers import basic
from buildbot.test import fakedb
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.state import StateTestMixin

if TYPE_CHECKING:
    from collections.abc import Callable

    from buildbot.changes.changes import Change
    from buildbot.changes.filter import ChangeFilter
    from buildbot.process.properties import Properties


class CommonStuffMixin:
    async def makeScheduler(
        self, klass: type[basic.BaseBasicScheduler], **kwargs_override: Any
    ) -> basic.BaseBasicScheduler:
        kwargs: dict[str, Any] = {
            "name": "tsched",
            "treeStableTimer": 60,
            "builderNames": ['tbuild'],
        }
        kwargs.update(kwargs_override)

        await self.master.db.insert_test_data([  # type: ignore[attr-defined]
            fakedb.Builder(name=builderName) for builderName in kwargs['builderNames']
        ])
        sched = await self.attachScheduler(klass(**kwargs), self.OBJECTID, self.SCHEDULERID)  # type: ignore[attr-defined]

        # keep track of builds in self.events
        self.events: list[str] = []

        @self.assertArgSpecMatches(sched.addBuildsetForChanges)  # type: ignore[attr-defined]
        def addBuildsetForChanges(
            waited_for: bool = False,
            reason: str = '',
            external_idstring: str | None = None,
            changeids: list[int] | None = None,
            builderNames: Any = None,
            properties: Properties | None = None,
            priority: int | Callable[..., int] | None = None,
            **kw: Any,
        ) -> defer.Deferred[None]:
            self.assertEqual(external_idstring, None)  # type: ignore[attr-defined]
            self.assertEqual(reason, sched.reason)  # type: ignore[attr-defined]
            self.events.append(f"B{repr(changeids).replace(' ', '')}@{int(self.reactor.seconds())}")  # type: ignore[attr-defined]
            return defer.succeed(None)

        sched.addBuildsetForChanges = addBuildsetForChanges

        # see self.assertConsumingChanges
        self.consumingChanges = None

        def startConsumingChanges(**kwargs: Any) -> defer.Deferred[None]:
            self.consumingChanges = kwargs
            return defer.succeed(None)

        sched.startConsumingChanges = startConsumingChanges

        return sched

    def assertConsumingChanges(self, **kwargs: Any) -> None:
        self.assertEqual(self.consumingChanges, kwargs)  # type: ignore[attr-defined]


class BaseBasicScheduler(
    CommonStuffMixin, scheduler.SchedulerMixin, StateTestMixin, TestReactorMixin, unittest.TestCase
):
    OBJECTID = 244
    SCHEDULERID = 4

    # a custom subclass since we're testing the base class.  This basically
    # re-implements SingleBranchScheduler, but with more asserts
    class Subclass(basic.BaseBasicScheduler):
        timer_started = False

        def getChangeFilter(self, *args: Any, **kwargs: Any) -> ChangeFilter | None:
            return kwargs.get('change_filter')

        def getTimerNameForChange(self, change: Change) -> str:
            self.timer_started = True
            return "xxx"

        def getChangeClassificationsForTimer(
            self, sched_id: int, timer_name: str
        ) -> defer.Deferred[dict[int, bool]]:
            assert timer_name == "xxx"
            assert sched_id == BaseBasicScheduler.SCHEDULERID
            return self.master.db.schedulers.getChangeClassifications(sched_id)

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    async def mkch(self, **kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
        # create changeset and insert in database.
        chd: dict[str, Any] = {"branch": 'master', "project": '', "repository": ''}
        chd.update(kwargs)
        ch = self.makeFakeChange(**chd)
        # fakedb.Change requires changeid instead of number
        chd['changeid'] = chd['number']
        sourcestampid = chd['number'] + 100
        del chd['number']
        await self.master.db.insert_test_data([
            fakedb.Change(sourcestampid=sourcestampid, **chd),
            fakedb.SourceStamp(id=sourcestampid),
        ])
        return ch

    # tests

    def test_constructor_positional_exception(self) -> None:
        with self.assertRaises(TypeError):
            self.Subclass("tsched", "master", 60)  # type: ignore[call-arg]

    async def test_activate_no_treeStableTimer(self) -> None:
        cf = mock.Mock('cf')
        fII = mock.Mock('fII')
        await self.makeScheduler(
            self.Subclass, treeStableTimer=None, change_filter=cf, fileIsImportant=fII
        )

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=92),
            fakedb.Change(changeid=20),
        ])

        await self.master.db.schedulers.classifyChanges(self.SCHEDULERID, {20: True})

        await self.master.startService()

        # check that the scheduler has started to consume changes, and the
        # classifications *have* been flushed, since they will not be used
        self.assertConsumingChanges(fileIsImportant=fII, change_filter=cf, onlyImportant=False)
        await self.assert_classifications(self.SCHEDULERID, {})

    async def test_activate_treeStableTimer(self) -> None:
        cf = mock.Mock()
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=10, change_filter=cf)

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=92),
            fakedb.Change(changeid=20),
        ])
        await self.master.db.schedulers.classifyChanges(self.SCHEDULERID, {20: True})

        await self.master.startService()

        # check that the scheduler has started to consume changes, and no
        # classifications have been flushed.  Furthermore, the existing
        # classification should have been acted on, so the timer should be
        # running
        self.assertConsumingChanges(fileIsImportant=None, change_filter=cf, onlyImportant=False)
        await self.assert_classifications(self.SCHEDULERID, {20: True})
        self.assertTrue(sched.timer_started)  # type: ignore[attr-defined]
        self.reactor.advance(10)

    async def test_gotChange_no_treeStableTimer_unimportant(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=None, branch='master')
        await self.master.startService()

        await sched.gotChange(await self.mkch(branch='master', number=13), False)  # type: ignore[arg-type]

        self.assertEqual(self.events, [])

    async def test_gotChange_no_treeStableTimer_important(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=None, branch='master')

        await self.master.startService()

        await sched.gotChange(await self.mkch(branch='master', number=13), True)  # type: ignore[arg-type]

        self.assertEqual(self.events, ['B[13]@0'])

    async def test_gotChange_treeStableTimer_unimportant(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=10, branch='master')
        await self.master.startService()

        await sched.gotChange(await self.mkch(branch='master', number=13), False)  # type: ignore[arg-type]

        self.assertEqual(self.events, [])
        self.reactor.advance(10)
        self.assertEqual(self.events, [])

    async def test_gotChange_treeStableTimer_important(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=10, branch='master')

        await self.master.startService()

        await sched.gotChange(await self.mkch(branch='master', number=13), True)  # type: ignore[arg-type]
        self.reactor.advance(10)

        self.assertEqual(self.events, ['B[13]@10'])

    async def test_gotChange_treeStableTimer_sequence(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=9, branch='master')
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=92),
            fakedb.Change(changeid=1, branch='master', when_timestamp=1110),
            fakedb.ChangeFile(changeid=1, filename='readme.txt'),
            fakedb.Change(changeid=2, branch='master', when_timestamp=2220),
            fakedb.ChangeFile(changeid=2, filename='readme.txt'),
            fakedb.Change(changeid=3, branch='master', when_timestamp=3330),
            fakedb.ChangeFile(changeid=3, filename='readme.txt'),
            fakedb.Change(changeid=4, branch='master', when_timestamp=4440),
            fakedb.ChangeFile(changeid=4, filename='readme.txt'),
        ])
        await self.master.startService()

        self.reactor.advance(2220)

        # this important change arrives at 2220, so the stable timer will last
        # until 2229
        await sched.gotChange(self.makeFakeChange(branch='master', number=1, when=2220), True)  # type: ignore[arg-type]
        self.assertEqual(self.events, [])
        await self.assert_classifications(self.SCHEDULERID, {1: True})

        # but another (unimportant) change arrives before then
        self.reactor.advance(6)  # to 2226
        self.assertEqual(self.events, [])

        await sched.gotChange(self.makeFakeChange(branch='master', number=2, when=2226), False)  # type: ignore[arg-type]
        self.assertEqual(self.events, [])
        await self.assert_classifications(self.SCHEDULERID, {1: True, 2: False})

        self.reactor.advance(3)  # to 2229
        self.assertEqual(self.events, [])

        self.reactor.advance(3)  # to 2232
        self.assertEqual(self.events, [])

        # another important change arrives at 2232
        await sched.gotChange(self.makeFakeChange(branch='master', number=3, when=2232), True)  # type: ignore[arg-type]
        self.assertEqual(self.events, [])
        await self.assert_classifications(self.SCHEDULERID, {1: True, 2: False, 3: True})

        self.reactor.advance(3)  # to 2235
        self.assertEqual(self.events, [])

        # finally, time to start the build!
        self.reactor.advance(6)  # to 2241
        self.assertEqual(self.events, ['B[1,2,3]@2241'])
        await self.assert_classifications(self.SCHEDULERID, {})

    async def test_enabled_callback(self) -> None:
        sched = await self.makeScheduler(self.Subclass)
        await self.master.startService()

        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)

    async def test_disabled_activate(self) -> None:
        sched = await self.makeScheduler(self.Subclass)
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.activate()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def test_disabled_deactivate(self) -> None:
        sched = await self.makeScheduler(self.Subclass)
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.deactivate()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def test_disabled_reconfig(self) -> None:
        sched = await self.makeScheduler(self.Subclass, treeStableTimer=None)
        await self.master.startService()
        await sched._enabledCallback(None, {'enabled': False})  # type: ignore[arg-type]
        self.consumingChanges = None

        new_sched = self.Subclass(
            name='tsched', builderNames=['tbuild'], treeStableTimer=None, onlyImportant=True
        )
        await sched.reconfigServiceWithSibling(new_sched)
        self.assertEqual(sched.enabled, False)
        self.assertIsNone(self.consumingChanges)

        await sched._enabledCallback(None, {'enabled': True})  # type: ignore[arg-type]
        self.assertConsumingChanges(fileIsImportant=None, change_filter=None, onlyImportant=True)


class SingleBranchScheduler(
    CommonStuffMixin, scheduler.SchedulerMixin, StateTestMixin, TestReactorMixin, unittest.TestCase
):
    SCHEDULERID = 245
    OBJECTID = 224455

    codebases = {
        'a': {'repository': "", 'branch': 'master'},
        'b': {'repository': "", 'branch': 'master'},
    }

    async def makeFullScheduler(self, **kwargs: Any) -> basic.SingleBranchScheduler:
        await self.master.db.insert_test_data([
            fakedb.Builder(name=builderName) for builderName in kwargs['builderNames']
        ])
        sched = await self.attachScheduler(
            basic.SingleBranchScheduler(**kwargs),
            self.OBJECTID,
            self.SCHEDULERID,
            overrideBuildsetMethods=True,
        )
        return sched

    def mkbs(self, **kwargs: Any) -> dict[str, Any]:
        # create buildset for expected_buildset in assertBuildset.
        bs = {
            "reason": self.sched.reason,
            "external_idstring": None,
            "sourcestampsetid": 100,
            "properties": [('scheduler', ('test', 'Scheduler'))],
        }
        bs.update(kwargs)
        return bs

    def mkss(self, **kwargs: Any) -> dict[str, Any]:
        # create sourcestamp for expected_sourcestamps in assertBuildset.
        ss = {"branch": 'master', "project": '', "repository": '', "sourcestampsetid": 100}
        ss.update(kwargs)
        return ss

    async def mkch(self, **kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
        # create changeset and insert in database.
        chd: dict[str, Any] = {"branch": 'master', "project": '', "repository": ''}
        chd.update(kwargs)
        ch = self.makeFakeChange(**chd)
        # fakedb.Change requires changeid instead of number
        chd['changeid'] = chd['number']
        sourcestampid = chd['number'] + 100
        del chd['number']
        await self.master.db.insert_test_data([
            fakedb.Change(sourcestampid=sourcestampid, **chd),
            fakedb.SourceStamp(id=sourcestampid),
        ])
        return ch

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    async def test_constructor_no_reason(self) -> None:
        sched = await self.makeScheduler(basic.SingleBranchScheduler, branch="master")
        await sched.configureService()
        self.assertEqual(
            sched.reason, "The SingleBranchScheduler scheduler named 'tsched' triggered this build"
        )

    async def test_constructor_reason(self) -> None:
        sched = await self.makeScheduler(
            basic.SingleBranchScheduler, branch="master", reason="Changeset"
        )
        await sched.configureService()
        self.assertEqual(sched.reason, "Changeset")

    def test_constructor_branch_mandatory(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            basic.SingleBranchScheduler(name="tsched", treeStableTimer=60)

    def test_constructor_no_branch_but_filter(self) -> None:
        # this shouldn't fail
        basic.SingleBranchScheduler(
            name="tsched", treeStableTimer=60, builderNames=['a', 'b'], change_filter=mock.Mock()
        )

    def test_constructor_branches_forbidden(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            basic.SingleBranchScheduler(name="tsched", treeStableTimer=60, branches='x')

    async def test_constructor_priority_none(self) -> None:
        sched = await self.makeScheduler(
            basic.SingleBranchScheduler, branch="master", priority=None
        )
        await sched.configureService()
        self.assertEqual(sched.priority, None)

    async def test_constructor_priority_int(self) -> None:
        sched = await self.makeScheduler(basic.SingleBranchScheduler, branch="master", priority=8)
        await sched.configureService()
        self.assertEqual(sched.priority, 8)

    async def test_constructor_priority_function(self) -> None:
        def sched_priority(builderNames: list[str], changesByCodebase: dict[str, list[Any]]) -> int:
            return 0

        sched = await self.makeScheduler(
            basic.SingleBranchScheduler, branch="master", priority=sched_priority
        )
        await sched.configureService()
        self.assertEqual(sched.priority, sched_priority)

    async def test_gotChange_treeStableTimer_important(self) -> None:
        # this looks suspiciously like the same test above, because SingleBranchScheduler
        # is about the same as the test subclass used above
        sched = await self.makeScheduler(
            basic.SingleBranchScheduler, treeStableTimer=10, branch='master'
        )

        await self.master.startService()

        change = await self.mkch(branch='master', number=13)
        await sched.gotChange(change, True)  # type: ignore[arg-type]
        self.reactor.advance(10)

        self.assertEqual(self.events, ['B[13]@10'])

    async def test_gotChange_createAbsoluteSourceStamps_saveCodebase(self) -> None:
        # check codebase is stored after receiving change.
        sched = await self.makeFullScheduler(
            name='test',
            builderNames=['test'],
            treeStableTimer=None,
            branch='master',
            codebases=self.codebases,
            createAbsoluteSourceStamps=True,
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.OBJECTID, name='test', class_name='SingleBranchScheduler')
        ])
        await self.master.startService()

        await sched.gotChange(
            await self.mkch(codebase='a', revision='1234:abc', repository='A', number=1),  # type: ignore[arg-type]
            True,
        )
        await sched.gotChange(
            await self.mkch(codebase='b', revision='2345:bcd', repository='B', number=2),  # type: ignore[arg-type]
            True,
        )

        await self.assert_state(
            self.OBJECTID,
            lastCodebases={
                'a': {
                    "branch": 'master',
                    "repository": 'A',
                    "revision": '1234:abc',
                    "lastChange": 1,
                },
                'b': {
                    "branch": 'master',
                    "repository": 'B',
                    "revision": '2345:bcd',
                    "lastChange": 2,
                },
            },
        )

    async def test_gotChange_createAbsoluteSourceStamps_older_change(self) -> None:
        # check codebase is not stored if it's older than the most recent
        sched = await self.makeFullScheduler(
            name='test',
            builderNames=['test'],
            treeStableTimer=None,
            branch='master',
            codebases=self.codebases,
            createAbsoluteSourceStamps=True,
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.OBJECTID, name='test', class_name='SingleBranchScheduler'),
            fakedb.ObjectState(
                objectid=self.OBJECTID,
                name='lastCodebases',
                value_json='{"a": {"branch": "master", "repository": "A", '
                '"revision": "5555:def",  "lastChange": 20}}',
            ),
        ])

        await self.master.startService()

        # this change is not recorded, since it's older than
        # change 20
        await sched.gotChange(
            await self.mkch(codebase='a', revision='1234:abc', repository='A', number=10),  # type: ignore[arg-type]
            True,
        )

        await self.assert_state(
            self.OBJECTID,
            lastCodebases={
                'a': {
                    "branch": 'master',
                    "repository": 'A',
                    "revision": '5555:def',
                    "lastChange": 20,
                }
            },
        )

    async def test_getCodebaseDict(self) -> None:
        sched = await self.makeFullScheduler(
            name='test',
            builderNames=['test'],
            treeStableTimer=None,
            branch='master',
            codebases=self.codebases,
            createAbsoluteSourceStamps=True,
        )
        await self.master.startService()
        sched._lastCodebases = {
            'a': {"branch": 'master', "repository": 'A', "revision": '5555:def', "lastChange": 20}
        }

        cbd = await sched.getCodebaseDict('a')
        self.assertEqual(
            cbd, {"branch": 'master', "repository": 'A', "revision": '5555:def', "lastChange": 20}
        )

    async def test_getCodebaseDict_no_createAbsoluteSourceStamps(self) -> None:
        sched = await self.makeFullScheduler(
            name='test',
            builderNames=['test'],
            treeStableTimer=None,
            branch='master',
            codebases=self.codebases,
            createAbsoluteSourceStamps=False,
        )
        await self.master.startService()
        sched._lastCodebases = {
            'a': {"branch": 'master', "repository": 'A', "revision": '5555:def', "lastChange": 20}
        }

        cbd = sched.getCodebaseDict('a')
        # _lastCodebases is ignored
        self.assertEqual(cbd, {'branch': 'master', 'repository': ''})

    async def test_gotChange_with_priority(self) -> None:
        sched = await self.makeFullScheduler(
            name='test', builderNames=['test'], branch='master', priority=8
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.OBJECTID, name='test', class_name='SingleBranchScheduler')
        ])

        await self.master.startService()

        await sched.gotChange(
            await self.mkch(codebase='a', revision='1234:abc', repository='A', number=10),  # type: ignore[arg-type]
            True,
        )

        self.assertEqual(
            self.addBuildsetCalls,
            [
                (
                    'addBuildsetForChanges',
                    {
                        'waited_for': False,
                        'external_idstring': None,
                        'changeids': [10],
                        'properties': None,
                        'reason': "The SingleBranchScheduler scheduler named 'test' triggered this build",
                        'builderNames': None,
                        'priority': 8,
                    },
                )
            ],
        )


class AnyBranchScheduler(
    CommonStuffMixin, scheduler.SchedulerMixin, TestReactorMixin, unittest.TestCase
):
    SCHEDULERID = 6
    OBJECTID = 246

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    def test_constructor_branch_forbidden(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            basic.SingleBranchScheduler(name="tsched", treeStableTimer=60, branch='x')

    async def test_gotChange_treeStableTimer_multiple_branches(self) -> None:
        """Two changes with different branches get different treeStableTimers"""
        sched = await self.makeScheduler(
            basic.AnyBranchScheduler, treeStableTimer=10, branches=['master', 'devel', 'boring']
        )

        await self.master.startService()

        async def mkch(**kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
            ch = self.makeFakeChange(**kwargs)
            ch = await self.addFakeChange(ch)
            return ch

        await sched.gotChange(await mkch(branch='master', number=500), True)  # type: ignore[arg-type]
        self.reactor.advance(1)  # time is now 1
        await sched.gotChange(await mkch(branch='master', number=501), False)  # type: ignore[arg-type]
        await sched.gotChange(await mkch(branch='boring', number=502), False)  # type: ignore[arg-type]
        self.reactor.pump([1] * 4)  # time is now 5
        await sched.gotChange(await mkch(branch='devel', number=503), True)  # type: ignore[arg-type]
        self.reactor.pump([1] * 10)  # time is now 15

        self.assertEqual(self.events, ['B[500,501]@11', 'B[503]@15'])

    async def test_gotChange_treeStableTimer_multiple_repositories(self) -> None:
        """Two repositories, even with the same branch name, have different treeStableTimers"""
        sched = await self.makeScheduler(
            basic.AnyBranchScheduler, treeStableTimer=10, branches=['master']
        )

        await self.master.startService()

        async def mkch(**kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
            ch = self.makeFakeChange(**kwargs)
            ch = await self.addFakeChange(ch)
            return ch

        await sched.gotChange(await mkch(branch='master', repository="repo", number=500), True)  # type: ignore[arg-type]
        self.reactor.advance(1)  # time is now 1
        await sched.gotChange(await mkch(branch='master', repository="repo", number=501), False)  # type: ignore[arg-type]
        await sched.gotChange(
            await mkch(branch='master', repository="other_repo", number=502),  # type: ignore[arg-type]
            False,
        )
        self.reactor.pump([1] * 4)  # time is now 5
        await sched.gotChange(
            await mkch(branch='master', repository="other_repo", number=503),  # type: ignore[arg-type]
            True,
        )
        self.reactor.pump([1] * 10)  # time is now 15

        self.assertEqual(self.events, ['B[500,501]@11', 'B[502,503]@15'])

    async def test_gotChange_treeStableTimer_multiple_projects(self) -> None:
        """Two projects, even with the same branch name, have different treeStableTimers"""
        sched = await self.makeScheduler(
            basic.AnyBranchScheduler, treeStableTimer=10, branches=['master']
        )

        await self.master.startService()

        async def mkch(**kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
            ch = self.makeFakeChange(**kwargs)
            ch = await self.addFakeChange(ch)
            return ch

        await sched.gotChange(await mkch(branch='master', project="proj", number=500), True)  # type: ignore[arg-type]
        self.reactor.advance(1)  # time is now 1
        await sched.gotChange(await mkch(branch='master', project="proj", number=501), False)  # type: ignore[arg-type]
        await sched.gotChange(await mkch(branch='master', project="other_proj", number=502), False)  # type: ignore[arg-type]
        self.reactor.pump([1] * 4)  # time is now 5
        await sched.gotChange(await mkch(branch='master', project="other_proj", number=503), True)  # type: ignore[arg-type]
        self.reactor.pump([1] * 10)  # time is now 15

        self.assertEqual(self.events, ['B[500,501]@11', 'B[502,503]@15'])

    async def test_gotChange_treeStableTimer_multiple_codebases(self) -> None:
        """Two codebases, even with the same branch name, have different treeStableTimers"""
        sched = await self.makeScheduler(
            basic.AnyBranchScheduler, treeStableTimer=10, branches=['master']
        )

        await self.master.startService()

        async def mkch(**kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
            ch = self.makeFakeChange(**kwargs)
            ch = await self.addFakeChange(ch)
            return ch

        await sched.gotChange(await mkch(branch='master', codebase="base", number=500), True)  # type: ignore[arg-type]
        self.reactor.advance(1)  # time is now 1
        await sched.gotChange(await mkch(branch='master', codebase="base", number=501), False)  # type: ignore[arg-type]
        await sched.gotChange(await mkch(branch='master', codebase="other_base", number=502), False)  # type: ignore[arg-type]
        self.reactor.pump([1] * 4)  # time is now 5
        await sched.gotChange(await mkch(branch='master', codebase="other_base", number=503), True)  # type: ignore[arg-type]
        self.reactor.pump([1] * 10)  # time is now 15

        self.assertEqual(self.events, ['B[500,501]@11', 'B[502,503]@15'])
