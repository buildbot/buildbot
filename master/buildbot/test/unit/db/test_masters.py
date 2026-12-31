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

from twisted.trial import unittest

from buildbot.db import masters
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.util import epoch2datetime

if TYPE_CHECKING:
    from sqlalchemy import Connection


SOMETIME = 1348971992
SOMETIME_DT = epoch2datetime(SOMETIME)
OTHERTIME = 1008971992
OTHERTIME_DT = epoch2datetime(OTHERTIME)


class Tests(TestReactorMixin, unittest.TestCase):
    # common sample data

    master_row = [
        fakedb.Master(id=7, active=1, last_active=SOMETIME),
    ]

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.reactor.advance(SOMETIME)
        self.master = await fakemaster.make_master(self, wantDb=True)
        self.db = self.master.db

    async def test_findMasterId_new(self) -> None:
        id = await self.db.masters.findMasterId('master-7')
        masterdict = await self.db.masters.getMaster(id)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=id, name='master-7', active=False, last_active=SOMETIME_DT),
        )

    async def test_findMasterId_new_name_differs_only_by_case(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, name='some:master'),
        ])
        id = await self.db.masters.findMasterId('some:Master')
        masterdict = await self.db.masters.getMaster(id)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=id, name='some:Master', active=False, last_active=SOMETIME_DT),
        )

    async def test_findMasterId_exists(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, name='some:master'),
        ])
        id = await self.db.masters.findMasterId('some:master')
        self.assertEqual(id, 7)

    async def test_setMasterState_when_missing(self) -> None:
        activated = await self.db.masters.setMasterState(masterid=7, active=True)
        self.assertFalse(activated)

    async def test_setMasterState_true_when_active(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=1, last_active=OTHERTIME),
        ])
        activated = await self.db.masters.setMasterState(masterid=7, active=True)
        self.assertFalse(activated)  # it was already active
        masterdict = await self.db.masters.getMaster(7)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=7, name='master-7', active=True, last_active=SOMETIME_DT),
        )  # timestamp updated

    async def test_setMasterState_true_when_inactive(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=0, last_active=OTHERTIME),
        ])
        activated = await self.db.masters.setMasterState(masterid=7, active=True)
        self.assertTrue(activated)
        masterdict = await self.db.masters.getMaster(7)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=7, name='master-7', active=True, last_active=SOMETIME_DT),
        )

    async def test_setMasterState_false_when_active(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=1, last_active=OTHERTIME),
        ])
        deactivated = await self.db.masters.setMasterState(masterid=7, active=False)
        self.assertTrue(deactivated)
        masterdict = await self.db.masters.getMaster(7)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=7, name='master-7', active=False, last_active=OTHERTIME_DT),
        )

    async def test_setMasterState_false_when_inactive(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=0, last_active=OTHERTIME),
        ])
        deactivated = await self.db.masters.setMasterState(masterid=7, active=False)
        self.assertFalse(deactivated)
        masterdict = await self.db.masters.getMaster(7)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=7, name='master-7', active=False, last_active=OTHERTIME_DT),
        )

    async def test_getMaster(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=0, last_active=SOMETIME),
        ])
        masterdict = await self.db.masters.getMaster(7)
        self.assertIsInstance(masterdict, masters.MasterModel)
        self.assertEqual(
            masterdict,
            masters.MasterModel(id=7, name='master-7', active=False, last_active=SOMETIME_DT),
        )

    async def test_getMaster_missing(self) -> None:
        masterdict = await self.db.masters.getMaster(7)
        self.assertEqual(masterdict, None)

    async def test_getMasters(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, active=0, last_active=SOMETIME),
            fakedb.Master(id=8, active=1, last_active=OTHERTIME),
        ])
        masterlist = await self.db.masters.getMasters()
        for masterdict in masterlist:
            self.assertIsInstance(masterdict, masters.MasterModel)

        def masterKey(master: masters.MasterModel) -> int:
            return master.id

        expected = sorted(
            [
                masters.MasterModel(id=7, name='master-7', active=False, last_active=SOMETIME_DT),
                masters.MasterModel(id=8, name='master-8', active=True, last_active=OTHERTIME_DT),
            ],
            key=masterKey,
        )
        self.assertEqual(sorted(masterlist, key=masterKey), expected)

    async def test_setMasterState_false_deletes_links(self) -> None:
        await self.db.insert_test_data([
            fakedb.Master(id=7, name='some:master', active=1, last_active=OTHERTIME),
            fakedb.Scheduler(id=21),
            fakedb.SchedulerMaster(schedulerid=21, masterid=7),
        ])
        deactivated = await self.db.masters.setMasterState(masterid=7, active=False)
        self.assertTrue(deactivated)

        # check that the scheduler_masters row was deleted
        def thd(conn: Connection) -> None:
            tbl = self.db.model.scheduler_masters
            self.assertEqual(conn.execute(tbl.select()).fetchall(), [])

        await self.db.pool.do(thd)
