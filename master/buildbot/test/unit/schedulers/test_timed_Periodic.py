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

from twisted.internet import defer
from twisted.trial import unittest

from buildbot import config
from buildbot.schedulers import timed
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler

if TYPE_CHECKING:
    from buildbot.process.properties import Properties


class TestException(Exception):
    pass


class Periodic(scheduler.SchedulerMixin, TestReactorMixin, unittest.TestCase):
    OBJECTID = 23
    SCHEDULERID = 3

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    async def makeScheduler(
        self,
        firstBuildDuration: int = 0,
        firstBuildError: bool = False,
        exp_branch: str | None = None,
        **kwargs: Any,
    ) -> timed.Periodic:
        self.sched = sched = timed.Periodic(**kwargs)

        await self.attachScheduler(self.sched, self.OBJECTID, self.SCHEDULERID)

        # keep track of builds in self.events
        self.events: list[str] = []

        def addBuildsetForSourceStampsWithDefaults(
            reason: str,
            sourcestamps: list[dict[str, Any]] | None = None,
            waited_for: bool = False,
            properties: Properties | None = None,
            builderNames: list[str] | None = None,
            **kw: Any,
        ) -> defer.Deferred[None]:
            self.assertIn('Periodic scheduler named', reason)
            # TODO: check branch
            isFirst = not self.events
            if self.reactor.seconds() == 0 and firstBuildError:
                raise TestException()
            self.events.append(f'B@{int(self.reactor.seconds())}')
            if isFirst and firstBuildDuration:
                d: defer.Deferred[None] = defer.Deferred()
                self.reactor.callLater(firstBuildDuration, d.callback, None)
                return d
            return defer.succeed(None)

        sched.addBuildsetForSourceStampsWithDefaults = addBuildsetForSourceStampsWithDefaults  # type: ignore[assignment,method-assign]

        # handle state locally
        self.state: dict[str, Any] = {}

        def getState(k: str, default: Any) -> defer.Deferred[Any]:
            return defer.succeed(self.state.get(k, default))

        sched.getState = getState  # type: ignore[method-assign]

        def setState(k: str, v: Any) -> defer.Deferred[None]:
            self.state[k] = v
            return defer.succeed(None)

        sched.setState = setState  # type: ignore[assignment,method-assign]

        return sched

    # tests

    def test_constructor_invalid(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            timed.Periodic(name='test', builderNames=['test'], periodicBuildTimer=-2)

    async def test_constructor_no_reason(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=10)
        await sched.configureService()
        self.assertEqual(sched.reason, "The Periodic scheduler named 'test' triggered this build")

    async def test_constructor_reason(self) -> None:
        sched = await self.makeScheduler(
            name='test', builderNames=['test'], periodicBuildTimer=10, reason="periodic"
        )
        await sched.configureService()
        self.assertEqual(sched.reason, "periodic")

    async def test_iterations_simple(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await self.master.startService()

        await sched.activate()
        self.reactor.advance(0)  # let it trigger the first build
        while self.reactor.seconds() < 30:
            self.reactor.advance(1)
        self.assertEqual(self.events, ['B@0', 'B@13', 'B@26'])
        self.assertEqual(self.state.get('last_build'), 26)

        await sched.deactivate()

    async def test_iterations_simple_branch(self) -> None:
        await self.makeScheduler(
            exp_branch='newfeature',
            name='test',
            builderNames=['test'],
            periodicBuildTimer=13,
            branch='newfeature',
        )

        await self.master.startService()

        self.reactor.advance(0)  # let it trigger the first build
        while self.reactor.seconds() < 30:
            self.reactor.advance(1)
        self.assertEqual(self.events, ['B@0', 'B@13', 'B@26'])
        self.assertEqual(self.state.get('last_build'), 26)

    async def test_iterations_long(self) -> None:
        await self.makeScheduler(
            name='test', builderNames=['test'], periodicBuildTimer=10, firstBuildDuration=15
        )  # takes a while to start a build

        await self.master.startService()
        self.reactor.advance(0)  # let it trigger the first (longer) build
        while self.reactor.seconds() < 40:
            self.reactor.advance(1)
        self.assertEqual(self.events, ['B@0', 'B@15', 'B@25', 'B@35'])
        self.assertEqual(self.state.get('last_build'), 35)

    async def test_start_build_error(self) -> None:
        await self.makeScheduler(
            name='test', builderNames=['test'], periodicBuildTimer=10, firstBuildError=True
        )  # error during first build start

        await self.master.startService()
        self.reactor.advance(0)  # let it trigger the first (error) build
        while self.reactor.seconds() < 40:
            self.reactor.advance(1)
        self.assertEqual(self.events, ['B@10', 'B@20', 'B@30', 'B@40'])
        self.assertEqual(self.state.get('last_build'), 40)
        self.assertEqual(1, len(self.flushLoggedErrors(TestException)))

    async def test_iterations_stop_while_starting_build(self) -> None:
        sched = await self.makeScheduler(
            name='test', builderNames=['test'], periodicBuildTimer=13, firstBuildDuration=6
        )  # takes a while to start a build

        await self.master.startService()
        self.reactor.advance(0)  # let it trigger the first (longer) build
        self.reactor.advance(3)  # get partway into that build

        d = sched.deactivate()  # begin stopping the service
        d.addCallback(lambda _: self.events.append(f'STOP@{int(self.reactor.seconds())}'))  # type: ignore[unused-awaitable]

        # run the clock out
        while self.reactor.seconds() < 40:
            self.reactor.advance(1)

        # note that the deactivate completes after the first build completes, and no
        # subsequent builds occur
        self.assertEqual(self.events, ['B@0', 'STOP@6'])
        self.assertEqual(self.state.get('last_build'), 0)

        await d

    async def test_iterations_with_initial_state(self) -> None:
        await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        # so next build should start in 6s
        self.state['last_build'] = self.reactor.seconds() - 7

        await self.master.startService()
        self.reactor.advance(0)  # let it trigger the first build
        while self.reactor.seconds() < 30:
            self.reactor.advance(1)
        self.assertEqual(self.events, ['B@6', 'B@19'])
        self.assertEqual(self.state.get('last_build'), 19)

    async def test_getNextBuildTime_None(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await sched.configureService()
        # given None, build right away
        t = await sched.getNextBuildTime(None)
        self.assertEqual(t, 0)

    async def test_getNextBuildTime_given(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await sched.configureService()
        # given a time, add the periodicBuildTimer to it
        t = await sched.getNextBuildTime(20)
        self.assertEqual(t, 33)

    async def test_enabled_callback(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await self.master.startService()
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)

        await sched.deactivate()

    async def test_disabled_activate(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.activate()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def test_disabled_deactivate(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await self.master.startService()
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        await sched.deactivate()

    async def test_disabled_start_build(self) -> None:
        sched = await self.makeScheduler(name='test', builderNames=['test'], periodicBuildTimer=13)
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.startBuild()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def make_disabled_scheduler_and_reconfig(self, onlyIfChanged: bool) -> timed.Periodic:
        sched = await self.makeScheduler(
            name='test',
            builderNames=['test'],
            periodicBuildTimer=13,
            onlyIfChanged=onlyIfChanged,
        )
        await self.master.startService()
        self.assertTrue(sched.active)
        await sched._enabledCallback(None, {'enabled': False})  # type: ignore[arg-type]
        self.assertIsNone(sched._change_consumer)

        await sched.reconfigServiceWithSibling(
            timed.Periodic(
                name='test',
                builderNames=['test'],
                periodicBuildTimer=14,
                onlyIfChanged=onlyIfChanged,
            )
        )
        self.assertEqual(sched.enabled, False)
        return sched

    async def test_disabled_reconfig_does_not_consume_changes(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig(onlyIfChanged=True)
        self.assertIsNone(sched._change_consumer)

    async def test_disabled_reconfig_does_not_build(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig(onlyIfChanged=False)
        self.reactor.advance(100)
        self.assertEqual(self.events, [])
        self.assertIsNone(sched.actuateAtTimer)

    async def test_disabled_reconfig_then_enable(self) -> None:
        sched = await self.make_disabled_scheduler_and_reconfig(onlyIfChanged=True)
        await sched._enabledCallback(None, {'enabled': True})  # type: ignore[arg-type]
        self.assertIsNotNone(sched._change_consumer)
        await sched.deactivate()
