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

import time
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.schedulers import timed
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.config import ConfigErrorsMixin

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class NightlyBase(scheduler.SchedulerMixin, ConfigErrorsMixin, TestReactorMixin, unittest.TestCase):
    """detailed getNextBuildTime tests"""

    OBJECTID = 133
    SCHEDULERID = 33

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        yield self.setUpScheduler()

    def makeScheduler(
        self, firstBuildDuration: int = 0, **kwargs: Any
    ) -> defer.Deferred[timed.NightlyBase]:
        return self.attachScheduler(timed.NightlyBase(**kwargs), self.OBJECTID, self.SCHEDULERID)

    @defer.inlineCallbacks
    def do_getNextBuildTime_test(
        self, sched: timed.NightlyBase, *expectations: tuple[tuple[int, ...], tuple[int, ...]]
    ) -> InlineCallbacksType[None]:
        for lastActuated, expected in expectations:
            # convert from tuples to epoch time (in local timezone)
            lastActuated_ep, expected_ep = [
                time.mktime(
                    cast(
                        tuple[int, int, int, int, int, int, int, int, int],
                        t + (0,) * (8 - len(t)) + (-1,),
                    )
                )
                for t in (lastActuated, expected)
            ]
            got_ep = yield sched.getNextBuildTime(lastActuated_ep)
            self.assertEqual(
                got_ep, expected_ep, f"{lastActuated} -> {time.localtime(got_ep)} != {expected}"
            )

    @parameterized.expand([
        ("minute_out_of_range", {"minute": 60}, "60 * * * *"),
        ("empty_list", {"hour": []}, "0  * * *"),
        ("unknown_day_name", {"dayOfWeek": "mon,mno"}, "0 * * * mon,mno"),
        ("force_at", {"force_at_hour": 24}, "* 24 * * *"),
    ])
    def test_checkConfig_invalid_schedule(
        self, _name: str, schedule: dict[str, Any], cron_line: str
    ) -> None:
        with self.assertRaisesConfigError(
            f"Scheduler 'test' has an invalid schedule: '{cron_line}'"
        ):
            timed.NightlyBase(name='test', builderNames=['test'], **schedule)

    @parameterized.expand([
        ("int", {"dayOfWeek": 7}, 7),
        ("negative", {"dayOfWeek": -1}, -1),
        ("string", {"dayOfWeek": "mon,7"}, 7),
        ("list", {"dayOfWeek": [0, 7]}, 7),
        ("force_at", {"force_at_day_of_week": 7}, 7),
    ])
    def test_checkConfig_day_of_week_out_of_range(
        self, _name: str, schedule: dict[str, Any], day: int
    ) -> None:
        with self.assertRaisesConfigError(f"Scheduler 'test' has an invalid day of week: {day},"):
            timed.NightlyBase(name='test', builderNames=['test'], **schedule)

    @parameterized.expand([
        ("days_of_week", {"dayOfWeek": [0, 6]}),
        ("month_range", {"month": "jan-feb"}),
        ("month_list", {"month": "jan,dec"}),
        ("day_name_range", {"dayOfWeek": "mon-fri"}),
        ("first_monday_of_month", {"dayOfWeek": "1#1"}),
        ("last_monday_of_month", {"dayOfWeek": "L1"}),
        ("force_at_day_name_list", {"force_at_day_of_week": "mon,4"}),
    ])
    def test_checkConfig_valid_schedule(self, _name: str, schedule: dict[str, Any]) -> None:
        timed.NightlyBase(name='test', builderNames=['test'], **schedule)

    @defer.inlineCallbacks
    def test_getNextBuildTime_hourly(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'])
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 0, 0), (2011, 1, 1, 4, 0, 0)),
            ((2011, 1, 1, 3, 15, 0), (2011, 1, 1, 4, 0, 0)),
            ((2011, 1, 1, 3, 15, 1), (2011, 1, 1, 4, 0, 0)),
            ((2011, 1, 1, 3, 59, 1), (2011, 1, 1, 4, 0, 0)),
            ((2011, 1, 1, 3, 59, 59), (2011, 1, 1, 4, 0, 0)),
            ((2011, 1, 1, 23, 22, 22), (2011, 1, 2, 0, 0, 0)),
            ((2011, 1, 1, 23, 59, 0), (2011, 1, 2, 0, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_minutes_single(self) -> InlineCallbacksType[None]:
        # basically the same as .._hourly
        sched = yield self.makeScheduler(name='test', builderNames=['test'], minute=4)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 0, 0), (2011, 1, 1, 3, 4, 0)),
            ((2011, 1, 1, 3, 15, 0), (2011, 1, 1, 4, 4, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_minutes_multiple(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], minute=[4, 34])
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 0, 0), (2011, 1, 1, 3, 4, 0)),
            ((2011, 1, 1, 3, 15, 0), (2011, 1, 1, 3, 34, 0)),
            ((2011, 1, 1, 3, 34, 0), (2011, 1, 1, 4, 4, 0)),
            ((2011, 1, 1, 3, 59, 1), (2011, 1, 1, 4, 4, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_minutes_star(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], minute='*')
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 11, 30), (2011, 1, 1, 3, 12, 0)),
            ((2011, 1, 1, 3, 12, 0), (2011, 1, 1, 3, 13, 0)),
            ((2011, 1, 1, 3, 59, 0), (2011, 1, 1, 4, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_hours_single(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], hour=4)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 0), (2011, 1, 1, 4, 0)),
            ((2011, 1, 1, 13, 0), (2011, 1, 2, 4, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_hours_multiple(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], hour=[7, 19])
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 0), (2011, 1, 1, 7, 0)),
            ((2011, 1, 1, 7, 1), (2011, 1, 1, 19, 0)),
            ((2011, 1, 1, 18, 59), (2011, 1, 1, 19, 0)),
            ((2011, 1, 1, 19, 59), (2011, 1, 2, 7, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_hours_minutes(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], hour=13, minute=19)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 3, 11), (2011, 1, 1, 13, 19)),
            ((2011, 1, 1, 13, 19), (2011, 1, 2, 13, 19)),
            ((2011, 1, 1, 23, 59), (2011, 1, 2, 13, 19)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_month_single(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], month=3)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 2, 27, 3, 11), (2011, 3, 1, 0, 0)),
            # still hourly!
            ((2011, 3, 1, 1, 11), (2011, 3, 1, 2, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_month_multiple(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], month=[4, 6])
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 3, 30, 3, 11), (2011, 4, 1, 0, 0)),
            # still hourly!
            ((2011, 4, 1, 1, 11), (2011, 4, 1, 2, 0)),
            ((2011, 5, 29, 3, 11), (2011, 6, 1, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_month_dayOfMonth(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], month=[3, 6], dayOfMonth=[15]
        )
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 2, 12, 3, 11), (2011, 3, 15, 0, 0)),
            ((2011, 3, 12, 3, 11), (2011, 3, 15, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfMonth_single(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(name='test', builderNames=['test'], dayOfMonth=10)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 9, 3, 0), (2011, 1, 10, 0, 0)),
            # still hourly!
            ((2011, 1, 10, 3, 0), (2011, 1, 10, 4, 0)),
            ((2011, 1, 30, 3, 0), (2011, 2, 10, 0, 0)),
            ((2011, 12, 30, 11, 0), (2012, 1, 10, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfMonth_multiple(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfMonth=[10, 20, 30]
        )
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 9, 22, 0), (2011, 1, 10, 0, 0)),
            ((2011, 1, 19, 22, 0), (2011, 1, 20, 0, 0)),
            ((2011, 1, 29, 22, 0), (2011, 1, 30, 0, 0)),
            # no Feb 30!
            ((2011, 2, 29, 22, 0), (2011, 3, 10, 0, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfMonth_hours_minutes(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfMonth=15, hour=20, minute=30
        )
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 13, 22, 19), (2011, 1, 15, 20, 30)),
            ((2011, 1, 15, 19, 19), (2011, 1, 15, 20, 30)),
            ((2011, 1, 15, 20, 29), (2011, 1, 15, 20, 30)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_single(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek=1
        )  # Tuesday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 0, 0)),
            # still hourly!
            ((2011, 1, 4, 19, 19), (2011, 1, 4, 20, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_single_as_string(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek="1"
        )  # Tuesday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 0, 0)),
            # still hourly!
            ((2011, 1, 4, 19, 19), (2011, 1, 4, 20, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_multiple_as_string(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek="tue,3"
        )  # Tuesday, Thursday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 0, 0)),
            # still hourly!
            ((2011, 1, 4, 19, 19), (2011, 1, 4, 20, 0)),
            ((2011, 1, 5, 22, 19), (2011, 1, 6, 0, 0)),
            # still hourly!
            ((2011, 1, 6, 19, 19), (2011, 1, 6, 20, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_range_as_string(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek="0-4", hour=1
        )  # Monday to Friday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 22, 19), (2011, 1, 3, 1, 0)),
            ((2011, 1, 6, 22, 19), (2011, 1, 7, 1, 0)),
            ((2011, 1, 7, 22, 19), (2011, 1, 10, 1, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_range_ending_sunday(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek="5-6", hour=1
        )  # Saturday and Sunday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 1, 0, 19), (2011, 1, 1, 1, 0)),
            ((2011, 1, 1, 22, 19), (2011, 1, 2, 1, 0)),
            ((2011, 1, 2, 22, 19), (2011, 1, 8, 1, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_list_of_names(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek=["tue", 3], hour=1
        )  # Tuesday, Thursday (2011-1-1 was a Saturday)
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 1, 0)),
            ((2011, 1, 4, 22, 19), (2011, 1, 6, 1, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_multiple_hours(self) -> InlineCallbacksType[None]:
        # Tuesday, Thursday (2011-1-1 was a Saturday)
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek=[1, 3], hour=1
        )
        yield self.master.startService()

        yield self.do_getNextBuildTime_test(
            sched,
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 1, 0)),
            ((2011, 1, 4, 22, 19), (2011, 1, 6, 1, 0)),
        )

    @defer.inlineCallbacks
    def test_getNextBuildTime_dayOfWeek_dayOfMonth(self) -> InlineCallbacksType[None]:
        sched = yield self.makeScheduler(
            name='test', builderNames=['test'], dayOfWeek=[1, 4], dayOfMonth=5, hour=1
        )
        yield self.master.startService()
        yield self.do_getNextBuildTime_test(
            sched,
            # Tues
            ((2011, 1, 3, 22, 19), (2011, 1, 4, 1, 0)),
            # 5th
            ((2011, 1, 4, 22, 19), (2011, 1, 5, 1, 0)),
            # Thurs
            ((2011, 1, 5, 22, 19), (2011, 1, 7, 1, 0)),
        )
