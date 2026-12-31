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

from typing import Any

from twisted.trial import unittest

from buildbot.process import properties
from buildbot.schedulers import timed
from buildbot.test import fakedb
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.state import StateTestMixin


class NightlyTriggerable(
    scheduler.SchedulerMixin, TestReactorMixin, StateTestMixin, unittest.TestCase
):
    SCHEDULERID = 327
    OBJECTID = 1327

    async def makeScheduler(
        self, firstBuildDuration: int = 0, **kwargs: Any
    ) -> timed.NightlyTriggerable:
        sched = await self.attachScheduler(
            timed.NightlyTriggerable(**kwargs),
            self.OBJECTID,
            self.SCHEDULERID,
            overrideBuildsetMethods=True,
            createBuilderDB=True,
        )
        return sched

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    # utilities

    def assertBuildsetAdded(
        self,
        sourcestamps: list[dict[str, Any]] | None = None,
        properties: dict[str, tuple[Any, str]] | None = None,
        priority: int | None = None,
    ) -> None:
        if sourcestamps is None:
            sourcestamps = []
        if properties is None:
            properties = {}
        properties['scheduler'] = ('test', 'Scheduler')
        self.assertEqual(
            self.addBuildsetCalls,
            [
                (
                    'addBuildsetForSourceStampsWithDefaults',
                    {
                        "builderNames": None,  # uses the default
                        "priority": priority,
                        "properties": properties,
                        "reason": "The NightlyTriggerable scheduler named 'test' triggered this build",
                        "sourcestamps": sourcestamps,
                        "waited_for": False,
                    },
                ),
            ],
        )
        self.addBuildsetCalls = []

    def assertNoBuildsetAdded(self) -> None:
        self.assertEqual(self.addBuildsetCalls, [])

    # tests

    async def test_constructor_no_reason(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'])
        await sched.configureService()
        self.assertEqual(
            sched.reason, "The NightlyTriggerable scheduler named 'test' triggered this build"
        )

    async def test_constructor_reason(self) -> None:
        sched = await self.makeScheduler(
            name='test', builderNames=['test'], reason="hourlytriggerable"
        )
        await sched.configureService()
        self.assertEqual(sched.reason, "hourlytriggerable")

    async def test_constructor_month(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], month='1')
        await sched.configureService()
        self.assertEqual(sched.month, "1")

    async def test_timer_noBuilds(self) -> None:
        await self.makeScheduler(name='test', builderNames=['test'], minute=[5])
        await self.master.startService()

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertEqual(self.addBuildsetCalls, [])

    async def test_timer_oneTrigger(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )
        await self.master.startService()

        sched.trigger(
            False,
            [
                {
                    "revision": 'myrev',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "codebase": 'cb',
                },
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ]
        )

    async def test_timer_twoTriggers(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        await self.master.startService()

        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev1',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                }
            ],
            set_props=None,
        )
        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev2',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                }
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    # builds the second trigger's revision
                    "revision": 'myrev2',
                },
            ]
        )

    async def test_timer_oneTrigger_then_noBuild(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        await self.master.startService()

        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                }
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ]
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        # no trigger, so the second did not build
        self.assertNoBuildsetAdded()

    async def test_timer_oneTriggers_then_oneTrigger(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        await self.master.startService()

        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev1',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                }
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev1',
                },
            ]
        )

        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev2',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                }
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev2',
                },
            ]
        )

    async def test_savedTrigger(self) -> None:
        await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        value_json = (
            '[ [ {"codebase": "cb", "project": "p", "repository": "r", '
            '"branch": "br", "revision": "myrev"} ], {}, null, null ]'
        )

        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
            fakedb.ObjectState(
                objectid=self.SCHEDULERID, name='lastTrigger', value_json=value_json
            ),
        ])

        await self.master.startService()

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ]
        )

    async def test_savedTrigger_dict(self) -> None:
        await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        value_json = (
            '[ { "cb": {"codebase": "cb", "project": "p", "repository": "r", '
            '"branch": "br", "revision": "myrev"} }, {}, null, null ]'
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
            fakedb.ObjectState(
                objectid=self.SCHEDULERID, name='lastTrigger', value_json=value_json
            ),
        ])

        await self.master.startService()

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ]
        )

    async def test_saveTrigger(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
        ])

        await self.master.startService()

        _, d = sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                },
            ],
            set_props=None,
        )

        await d
        await self.assert_state(
            self.SCHEDULERID,
            lastTrigger=[
                [
                    {
                        "codebase": 'cb',
                        "revision": 'myrev',
                        "branch": 'br',
                        "project": 'p',
                        "repository": 'r',
                    },
                ],
                {},
                None,
                None,
                None,
            ],
        )

    async def test_saveTrigger_noTrigger(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
        ])

        await self.master.startService()

        _, d = sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                },
            ],
            set_props=None,
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        await d
        await self.assert_state(self.SCHEDULERID, lastTrigger=None)

    async def test_triggerProperties(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
        ])

        await self.master.startService()

        sched.trigger(
            False,
            [
                {
                    "codebase": 'cb',
                    "revision": 'myrev',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                },
            ],
            properties.Properties(testprop='test'),
        )

        await self.assert_state(
            self.SCHEDULERID,
            lastTrigger=[
                [
                    {
                        "codebase": 'cb',
                        "revision": 'myrev',
                        "branch": 'br',
                        "project": 'p',
                        "repository": 'r',
                    },
                ],
                {'testprop': ['test', 'TEST']},
                None,
                None,
                None,
            ],
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            properties={"testprop": ('test', 'TEST')},
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ],
        )

    async def test_savedProperties(self) -> None:
        await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
        )

        value_json = (
            '[ [ {"codebase": "cb", "project": "p", "repository": "r", '
            '"branch": "br", "revision": "myrev"} ], '
            '{"testprop": ["test", "TEST"]}, null, null ]'
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
            fakedb.ObjectState(
                objectid=self.SCHEDULERID, name='lastTrigger', value_json=value_json
            ),
        ])

        await self.master.startService()

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            properties={'testprop': ('test', 'TEST')},
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ],
        )

    async def test_trigger_priority(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
            priority=3,
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
        ])

        await self.master.startService()

        sourcestamp: dict[str, str | int | bytes | None] = {
            "codebase": 'cb',
            "revision": 'myrev',
            "branch": 'br',
            "project": 'p',
            "repository": 'r',
        }
        _, d = sched.trigger(False, [sourcestamp], set_props=None, priority=7)
        await d

        await self.assert_state(
            self.SCHEDULERID,
            lastTrigger=[[sourcestamp], {}, None, None, 7],
        )

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(sourcestamps=[sourcestamp], priority=7)

    async def test_trigger_no_priority(self) -> None:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
            priority=3,
        )
        await self.master.startService()

        sourcestamp: dict[str, str | int | bytes | None] = {
            "codebase": 'cb',
            "revision": 'myrev',
            "branch": 'br',
            "project": 'p',
            "repository": 'r',
        }
        sched.trigger(False, [sourcestamp], set_props=None)

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(sourcestamps=[sourcestamp], priority=3)

    async def test_savedTrigger_priority(self) -> None:
        await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
            priority=3,
        )

        value_json = (
            '[ [ {"codebase": "cb", "project": "p", "repository": "r", '
            '"branch": "br", "revision": "myrev"} ], {}, null, null, 9 ]'
        )
        await self.master.db.insert_test_data([
            fakedb.Object(id=self.SCHEDULERID, name='test', class_name='NightlyTriggerable'),
            fakedb.ObjectState(
                objectid=self.SCHEDULERID, name='lastTrigger', value_json=value_json
            ),
        ])

        await self.master.startService()

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(
            sourcestamps=[
                {
                    "codebase": 'cb',
                    "branch": 'br',
                    "project": 'p',
                    "repository": 'r',
                    "revision": 'myrev',
                },
            ],
            priority=9,
        )

    async def test_trigger_priority_function_overridden(self) -> None:
        calls: list[tuple[list[str], dict[str, list[Any]]]] = []

        def sched_priority(builderNames: list[str], changesByCodebase: dict[str, list[Any]]) -> int:
            calls.append((builderNames, changesByCodebase))
            return 42

        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            minute=[5],
            codebases={'cb': {'repository': 'annoying'}},
            priority=sched_priority,
        )
        await self.master.startService()

        sourcestamp: dict[str, str | int | bytes | None] = {
            "codebase": 'cb',
            "revision": 'myrev',
            "branch": 'br',
            "project": 'p',
            "repository": 'r',
        }
        sched.trigger(False, [sourcestamp], set_props=None, priority=7)

        self.reactor.advance(60 * 60)  # Run for 1h

        self.assertBuildsetAdded(sourcestamps=[sourcestamp], priority=7)
        self.assertEqual(calls, [])

    async def make_disabled_scheduler_and_reconfig(
        self,
    ) -> timed.NightlyTriggerable:
        sched = await self.makeScheduler(
            name='test', builderNames=['test'], minute=[5], createAbsoluteSourceStamps=True
        )
        await self.master.startService()
        self.assertTrue(sched.active)
        await sched._enabledCallback(None, {'enabled': False})  # type: ignore[arg-type]
        self.assertIsNone(sched._change_consumer)

        await sched.reconfigServiceWithSibling(
            timed.NightlyTriggerable(
                name='test', builderNames=['test'], minute=[6], createAbsoluteSourceStamps=True
            )
        )
        self.assertEqual(sched.enabled, False)
        return sched

    async def test_disabled_reconfig_does_not_consume_changes(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig()
        self.assertIsNone(sched._change_consumer)

    async def test_disabled_reconfig_does_not_build(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig()
        sched.trigger(False, [{"codebase": '', "revision": 'myrev'}], set_props=None)
        self.reactor.advance(60 * 60)
        self.assertNoBuildsetAdded()
        self.assertIsNone(sched.actuateAtTimer)

    async def test_disabled_reconfig_then_enable(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig()
        await sched._enabledCallback(None, {'enabled': True})  # type: ignore[arg-type]
        self.assertIsNotNone(sched._change_consumer)
        await sched.deactivate()
