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
from twisted.python import failure
from twisted.trial import unittest

from buildbot.data import schedulers
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import endpoint
from buildbot.test.util import interfaces
from buildbot.util import epoch2datetime


class SchedulerEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = schedulers.SchedulerEndpoint
    resourceTypeClass = schedulers.Scheduler

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.Master(id=33, active=1),
            fakedb.Scheduler(id=13, name='some:scheduler'),
            fakedb.Scheduler(id=14, name='other:scheduler'),
            fakedb.SchedulerMaster(schedulerid=14, masterid=22),
            fakedb.Scheduler(id=15, name='another:scheduler'),
            fakedb.SchedulerMaster(schedulerid=15, masterid=33),
        ])

    async def test_get_existing(self) -> None:
        scheduler = await self.callGet(('schedulers', 14))

        self.validateData(scheduler)
        self.assertEqual(scheduler['name'], 'other:scheduler')

    async def test_get_no_master(self) -> None:
        scheduler = await self.callGet(('schedulers', 13))

        self.validateData(scheduler)
        self.assertEqual(scheduler['master'], None)

    async def test_get_masterid_existing(self) -> None:
        scheduler = await self.callGet(('masters', 22, 'schedulers', 14))

        self.validateData(scheduler)
        self.assertEqual(scheduler['name'], 'other:scheduler')

    async def test_get_masterid_no_match(self) -> None:
        scheduler = await self.callGet(('masters', 33, 'schedulers', 13))

        self.assertEqual(scheduler, None)

    async def test_get_masterid_missing(self) -> None:
        scheduler = await self.callGet(('masters', 99, 'schedulers', 13))

        self.assertEqual(scheduler, None)

    async def test_get_missing(self) -> None:
        scheduler = await self.callGet(('schedulers', 99))

        self.assertEqual(scheduler, None)

    async def test_action_enable(self) -> None:
        r = await self.callControl("enable", {'enabled': False}, ('schedulers', 13))
        self.assertEqual(r, None)


class SchedulersEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = schedulers.SchedulersEndpoint
    resourceTypeClass = schedulers.Scheduler

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.Master(id=33, active=1),
            fakedb.Scheduler(id=13, name='some:scheduler'),
            fakedb.Scheduler(id=14, name='other:scheduler'),
            fakedb.SchedulerMaster(schedulerid=14, masterid=22),
            fakedb.Scheduler(id=15, name='another:scheduler'),
            fakedb.SchedulerMaster(schedulerid=15, masterid=33),
            fakedb.Scheduler(id=16, name='wholenother:scheduler'),
            fakedb.SchedulerMaster(schedulerid=16, masterid=33),
        ])

    async def test_get(self) -> None:
        schedulers = await self.callGet(('schedulers',))

        for m in schedulers:
            self.validateData(m)

        self.assertEqual(sorted([m['schedulerid'] for m in schedulers]), [13, 14, 15, 16])

    async def test_get_masterid(self) -> None:
        schedulers = await self.callGet(('masters', 33, 'schedulers'))

        for m in schedulers:
            self.validateData(m)

        self.assertEqual(sorted([m['schedulerid'] for m in schedulers]), [15, 16])

    async def test_get_masterid_missing(self) -> None:
        schedulers = await self.callGet(('masters', 23, 'schedulers'))

        self.assertEqual(schedulers, [])


class Scheduler(TestReactorMixin, interfaces.InterfaceTests, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantMq=True, wantDb=True, wantData=True)
        self.rtype = schedulers.Scheduler(self.master)  # type: ignore[arg-type]

    def test_signature_schedulerEnable(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.schedulerEnable, self.rtype.schedulerEnable
        )
        def schedulerEnable(self: object, schedulerid: int, v: bool) -> None:
            pass

    async def test_schedulerEnable(self) -> None:
        SOMETIME = 1348971992
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0, last_active=SOMETIME),
            fakedb.Scheduler(id=13, name='some:scheduler'),
            fakedb.SchedulerMaster(schedulerid=13, masterid=22),
        ])
        await self.rtype.schedulerEnable(13, False)
        self.master.mq.assertProductions([
            (
                ('schedulers', '13', 'updated'),
                {
                    'enabled': False,
                    'master': {
                        'active': False,
                        'last_active': epoch2datetime(SOMETIME),
                        'masterid': 22,
                        'name': 'master-22',
                    },
                    'name': 'some:scheduler',
                    'schedulerid': 13,
                },
            )
        ])
        await self.rtype.schedulerEnable(13, True)
        self.master.mq.assertProductions([
            (
                ('schedulers', '13', 'updated'),
                {
                    'enabled': True,
                    'master': {
                        'active': False,
                        'last_active': epoch2datetime(SOMETIME),
                        'masterid': 22,
                        'name': 'master-22',
                    },
                    'name': 'some:scheduler',
                    'schedulerid': 13,
                },
            )
        ])

    def test_signature_findSchedulerId(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.findSchedulerId,  # fake
            self.rtype.findSchedulerId,
        )  # real
        def findSchedulerId(self: object, name: str) -> None:
            pass

    async def test_findSchedulerId(self) -> None:
        self.master.db.schedulers.findSchedulerId = mock.Mock(return_value=defer.succeed(10))  # type: ignore[method-assign]
        self.assertEqual(await self.rtype.findSchedulerId('sch'), 10)
        self.master.db.schedulers.findSchedulerId.assert_called_with('sch')

    def test_signature_trySetSchedulerMaster(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.trySetSchedulerMaster,  # fake
            self.rtype.trySetSchedulerMaster,
        )  # real
        def trySetSchedulerMaster(self: object, schedulerid: int, masterid: int) -> None:
            pass

    async def test_trySetSchedulerMaster_succeeds(self) -> None:
        self.master.db.schedulers.setSchedulerMaster = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]

        result = await self.rtype.trySetSchedulerMaster(10, 20)

        self.assertTrue(result)
        self.master.db.schedulers.setSchedulerMaster.assert_called_with(10, 20)

    async def test_trySetSchedulerMaster_fails(self) -> None:
        d = defer.fail(failure.Failure(schedulers.SchedulerAlreadyClaimedError('oh noes')))

        self.master.db.schedulers.setSchedulerMaster = mock.Mock(return_value=d)  # type: ignore[method-assign]
        result = await self.rtype.trySetSchedulerMaster(10, 20)

        self.assertFalse(result)

    async def test_trySetSchedulerMaster_raisesOddException(self) -> None:
        d = defer.fail(failure.Failure(RuntimeError('oh noes')))

        self.master.db.schedulers.setSchedulerMaster = mock.Mock(return_value=d)  # type: ignore[method-assign]

        try:
            await self.rtype.trySetSchedulerMaster(10, 20)
        except RuntimeError:
            pass
        else:
            self.fail("The RuntimeError did not propagate")

    async def test__masterDeactivated(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.Scheduler(id=13, name='some:scheduler'),
            fakedb.SchedulerMaster(schedulerid=13, masterid=22),
            fakedb.Scheduler(id=14, name='other:scheduler'),
            fakedb.SchedulerMaster(schedulerid=14, masterid=22),
        ])
        await self.rtype._masterDeactivated(22)
        self.assertIsNone(await self.master.db.schedulers.get_scheduler_master(13))
        self.assertIsNone(await self.master.db.schedulers.get_scheduler_master(14))
