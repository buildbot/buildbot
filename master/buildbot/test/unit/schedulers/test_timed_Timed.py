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

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.schedulers import timed
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler


class Timed(scheduler.SchedulerMixin, TestReactorMixin, unittest.TestCase):
    OBJECTID = 928754

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    class Subclass(timed.Timed):
        def getNextBuildTime(self, lastActuation: float | None) -> defer.Deferred[float | None]:
            self.got_lastActuation = lastActuation
            return defer.succeed((lastActuation or 1000) + 60)

        def startBuild(self) -> defer.Deferred[None]:
            self.started_build = True
            return defer.succeed(None)

    async def makeScheduler(self, firstBuildDuration: int = 0, **kwargs: Any) -> Subclass:
        sched = await self.attachScheduler(self.Subclass(**kwargs), self.OBJECTID)  # type: ignore[call-arg]
        return sched

    # tests

    # note that most of the heavy-lifting for testing this class is handled by
    # the subclasses' tests, as that's the more natural place for it
