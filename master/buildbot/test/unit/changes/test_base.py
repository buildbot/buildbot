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

from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.changes import base
from buildbot.config import ConfigErrors
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import changesource


class TestChangeSource(changesource.ChangeSourceMixin, TestReactorMixin, unittest.TestCase):
    timeout = 120

    class Subclass(base.ChangeSource):
        pass

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpChangeSource()

    async def test_activation(self) -> None:
        cs = self.Subclass(name=self.DEFAULT_NAME)
        cs.activate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]
        cs.deactivate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]

        # set the changesourceid, and claim the changesource on another master
        await self.attachChangeSource(cs)
        await self.setChangeSourceToMaster(self.OTHER_MASTER_ID)

        await cs.startService()
        self.reactor.advance(cs.POLL_INTERVAL_SEC / 2)
        self.reactor.advance(cs.POLL_INTERVAL_SEC / 5)
        self.reactor.advance(cs.POLL_INTERVAL_SEC / 5)
        self.assertFalse(cs.activate.called)
        self.assertFalse(cs.deactivate.called)
        self.assertFalse(cs.active)
        self.assertEqual(cs.serviceid, self.DUMMY_CHANGESOURCE_ID)

        # clear that masterid
        await cs.stopService()
        await self.setChangeSourceToMaster(None)

        await cs.startService()
        self.reactor.advance(cs.POLL_INTERVAL_SEC)
        self.assertTrue(cs.activate.called)
        self.assertFalse(cs.deactivate.called)
        self.assertTrue(cs.active)

        # stop the service and see that deactivate is called
        await cs.stopService()
        self.assertTrue(cs.activate.called)
        self.assertTrue(cs.deactivate.called)
        self.assertFalse(cs.active)


class TestReconfigurablePollingChangeSource(
    changesource.ChangeSourceMixin, TestReactorMixin, unittest.TestCase
):
    class Subclass(base.ReconfigurablePollingChangeSource):
        pass

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()

        await self.setUpChangeSource()

        await self.attachChangeSource(self.Subclass(name=self.DEFAULT_NAME))

    async def runClockFor(self, secs: int) -> None:
        self.reactor.pump([0] + [1.0] * secs)

    async def test_config_negative_interval(self) -> None:
        try:
            await self.changesource.reconfigServiceWithSibling(
                self.Subclass(name="NegativePollInterval", pollInterval=-1, pollAtLaunch=False)
            )
        except ConfigErrors as e:
            self.assertEqual("interval must be >= 0: -1", e.errors[0])

    async def test_config_negative_random_delay_min(self) -> None:
        try:
            await self.changesource.reconfigServiceWithSibling(
                self.Subclass(
                    name="NegativePollRandomDelayMin",
                    pollInterval=1,
                    pollAtLaunch=False,
                    pollRandomDelayMin=-1,
                    pollRandomDelayMax=1,
                )
            )
        except ConfigErrors as e:
            self.assertEqual("min random delay must be >= 0: -1", e.errors[0])

    async def test_config_negative_random_delay_max(self) -> None:
        try:
            await self.changesource.reconfigServiceWithSibling(
                self.Subclass(
                    name="NegativePollRandomDelayMax",
                    pollInterval=1,
                    pollAtLaunch=False,
                    pollRandomDelayMin=1,
                    pollRandomDelayMax=-1,
                )
            )
        except ConfigErrors as e:
            self.assertEqual("max random delay must be >= 0: -1", e.errors[0])

    async def test_config_random_delay_min_gt_random_delay_max(self) -> None:
        try:
            await self.changesource.reconfigServiceWithSibling(
                self.Subclass(
                    name="PollRandomDelayMinGtPollRandomDelayMax",
                    pollInterval=1,
                    pollAtLaunch=False,
                    pollRandomDelayMin=2,
                    pollRandomDelayMax=1,
                )
            )
        except ConfigErrors as e:
            self.assertEqual("min random delay must be <= 1: 2", e.errors[0])

    async def test_config_random_delay_max_gte_interval(self) -> None:
        try:
            await self.changesource.reconfigServiceWithSibling(
                self.Subclass(
                    name="PollRandomDelayMaxGtePollInterval",
                    pollInterval=1,
                    pollAtLaunch=False,
                    pollRandomDelayMax=1,
                )
            )
        except ConfigErrors as e:
            self.assertEqual("max random delay must be < 1: 1", e.errors[0])

    async def test_loop_loops(self) -> None:
        # track when poll() gets called
        loops = []
        self.changesource.poll = lambda: loops.append(self.reactor.seconds())

        await self.startChangeSource()
        await self.changesource.reconfigServiceWithSibling(
            self.Subclass(name=self.DEFAULT_NAME, pollInterval=5, pollAtLaunch=False)
        )

        await self.runClockFor(12)
        # note that it does *not* poll at time 0
        self.assertEqual(loops, [5.0, 10.0])

    async def test_loop_exception(self) -> None:
        # track when poll() gets called
        loops = []

        def poll() -> None:
            loops.append(self.reactor.seconds())
            raise RuntimeError("oh noes")

        self.changesource.poll = poll

        await self.startChangeSource()
        await self.changesource.reconfigServiceWithSibling(
            self.Subclass(name=self.DEFAULT_NAME, pollInterval=5, pollAtLaunch=False)
        )

        await self.runClockFor(12)
        # note that it keeps looping after error
        self.assertEqual(loops, [5.0, 10.0])
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 2)

    async def test_poll_only_if_activated(self) -> None:
        """The polling logic only applies if the source actually starts!"""

        await self.setChangeSourceToMaster(self.OTHER_MASTER_ID)

        loops = []
        self.changesource.poll = lambda: loops.append(self.reactor.seconds())

        await self.startChangeSource()
        await self.changesource.reconfigServiceWithSibling(
            self.Subclass(name=self.DEFAULT_NAME, pollInterval=5, pollAtLaunch=False)
        )

        await self.runClockFor(12)

        # it doesn't do anything because it was already claimed
        self.assertEqual(loops, [])

    async def test_pollAtLaunch(self) -> None:
        # track when poll() gets called
        loops = []
        self.changesource.poll = lambda: loops.append(self.reactor.seconds())
        await self.startChangeSource()
        await self.changesource.reconfigServiceWithSibling(
            self.Subclass(name=self.DEFAULT_NAME, pollInterval=5, pollAtLaunch=True)
        )

        await self.runClockFor(12)

        # note that it *does* poll at time 0
        self.assertEqual(loops, [0.0, 5.0, 10.0])
