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

from twisted.trial import unittest

from buildbot.db import changesources
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin


def changeSourceKey(changeSource: changesources.ChangeSourceModel) -> int:
    return changeSource.id


class Tests(TestReactorMixin, unittest.TestCase):
    # test data

    cs42 = fakedb.ChangeSource(id=42, name='cool_source')
    cs87 = fakedb.ChangeSource(id=87, name='lame_source')

    master13 = fakedb.Master(id=13, name='m1', active=1)
    cs42master13 = fakedb.ChangeSourceMaster(changesourceid=42, masterid=13)

    master14 = fakedb.Master(id=14, name='m2', active=0)
    cs87master14 = fakedb.ChangeSourceMaster(changesourceid=87, masterid=14)

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantDb=True)
        self.db = self.master.db

    async def test_findChangeSourceId_new(self) -> None:
        """findChangeSourceId for a new changesource creates it"""
        id = await self.db.changesources.findChangeSourceId('csname')
        cs = await self.db.changesources.getChangeSource(id)
        assert cs is not None
        self.assertEqual(cs.name, 'csname')

    async def test_findChangeSourceId_existing(self) -> None:
        """findChangeSourceId gives the same answer for the same inputs"""
        id1 = await self.db.changesources.findChangeSourceId('csname')
        id2 = await self.db.changesources.findChangeSourceId('csname')
        self.assertEqual(id1, id2)

    async def test_setChangeSourceMaster_fresh(self) -> None:
        """setChangeSourceMaster with a good pair"""
        await self.db.insert_test_data([self.cs42, self.master13])
        await self.db.changesources.setChangeSourceMaster(42, 13)
        cs = await self.db.changesources.getChangeSource(42)
        assert cs is not None
        self.assertEqual(cs.masterid, 13)

    async def test_setChangeSourceMaster_inactive_but_linked(self) -> None:
        """Inactive changesource but already claimed by an active master"""
        await self.db.insert_test_data([
            self.cs87,
            self.master13,
            self.master14,
            self.cs87master14,
        ])
        with self.assertRaises(changesources.ChangeSourceAlreadyClaimedError):
            await self.db.changesources.setChangeSourceMaster(87, 13)

    async def test_setChangeSourceMaster_active(self) -> None:
        """Active changesource already claimed by an active master"""
        await self.db.insert_test_data([
            self.cs42,
            self.master13,
            self.cs42master13,
        ])
        with self.assertRaises(changesources.ChangeSourceAlreadyClaimedError):
            await self.db.changesources.setChangeSourceMaster(42, 14)

    async def test_setChangeSourceMaster_None(self) -> None:
        """A 'None' master disconnects the changesource"""
        await self.db.insert_test_data([
            self.cs87,
            self.master14,
            self.cs87master14,
        ])
        await self.db.changesources.setChangeSourceMaster(87, None)
        cs = await self.db.changesources.getChangeSource(87)
        assert cs is not None
        self.assertEqual(cs.masterid, None)

    async def test_setChangeSourceMaster_None_unowned(self) -> None:
        """A 'None' master for a disconnected changesource"""
        await self.db.insert_test_data([self.cs87])
        await self.db.changesources.setChangeSourceMaster(87, None)
        cs = await self.db.changesources.getChangeSource(87)
        assert cs is not None
        self.assertEqual(cs.masterid, None)

    async def test_getChangeSource(self) -> None:
        """getChangeSource for a changesource that exists"""
        await self.db.insert_test_data([self.cs87])
        cs = await self.db.changesources.getChangeSource(87)
        self.assertIsInstance(cs, changesources.ChangeSourceModel)
        self.assertEqual(cs, changesources.ChangeSourceModel(id=87, name='lame_source'))

    async def test_getChangeSource_missing(self) -> None:
        """getChangeSource for a changesource that doesn't exist"""
        cs = await self.db.changesources.getChangeSource(87)
        self.assertEqual(cs, None)

    async def test_getChangeSource_active(self) -> None:
        """getChangeSource for a changesource that exists and is active"""
        await self.db.insert_test_data([self.cs42, self.master13, self.cs42master13])
        cs = await self.db.changesources.getChangeSource(42)
        self.assertIsInstance(cs, changesources.ChangeSourceModel)
        self.assertEqual(
            cs, changesources.ChangeSourceModel(id=42, name='cool_source', masterid=13)
        )

    async def test_getChangeSource_inactive_but_linked(self) -> None:
        """getChangeSource for a changesource that is assigned but is inactive"""
        await self.db.insert_test_data([self.cs87, self.master14, self.cs87master14])
        cs = await self.db.changesources.getChangeSource(87)
        self.assertIsInstance(cs, changesources.ChangeSourceModel)
        self.assertEqual(
            cs, changesources.ChangeSourceModel(id=87, name='lame_source', masterid=14)
        )
        # row exists, but marked inactive

    async def test_getChangeSources(self) -> None:
        """getChangeSources returns all changesources"""
        await self.db.insert_test_data([
            self.cs42,
            self.master13,
            self.cs42master13,
            self.cs87,
        ])
        cslist = await self.db.changesources.getChangeSources()

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(
            sorted(cslist, key=changeSourceKey),
            sorted(
                [
                    changesources.ChangeSourceModel(id=42, name='cool_source', masterid=13),
                    changesources.ChangeSourceModel(id=87, name='lame_source', masterid=None),
                ],
                key=changeSourceKey,
            ),
        )

    async def test_getChangeSources_masterid(self) -> None:
        """getChangeSources returns all changesources for a given master"""
        await self.db.insert_test_data([
            self.cs42,
            self.master13,
            self.cs42master13,
            self.cs87,
        ])
        cslist = await self.db.changesources.getChangeSources(masterid=13)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(
            sorted(cslist, key=changeSourceKey),
            sorted(
                [
                    changesources.ChangeSourceModel(id=42, name='cool_source', masterid=13),
                ],
                key=changeSourceKey,
            ),
        )

    async def test_getChangeSources_active(self) -> None:
        """getChangeSources for (active changesources, all masters)"""
        await self.db.insert_test_data([self.cs42, self.master13, self.cs42master13, self.cs87])
        cslist = await self.db.changesources.getChangeSources(active=True)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(
            sorted(cslist),
            sorted([
                changesources.ChangeSourceModel(id=42, name='cool_source', masterid=13),
            ]),
        )

    async def test_getChangeSources_active_masterid(self) -> None:
        """getChangeSources returns (active changesources, given masters)"""
        await self.db.insert_test_data([self.cs42, self.master13, self.cs42master13, self.cs87])
        cslist = await self.db.changesources.getChangeSources(active=True, masterid=13)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(
            sorted(cslist),
            sorted([
                changesources.ChangeSourceModel(id=42, name='cool_source', masterid=13),
            ]),
        )

        cslist = await self.db.changesources.getChangeSources(active=True, masterid=14)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(sorted(cslist), [])

    async def test_getChangeSources_inactive(self) -> None:
        """getChangeSources returns (inactive changesources, all masters)"""
        await self.db.insert_test_data([self.cs42, self.master13, self.cs42master13, self.cs87])
        cslist = await self.db.changesources.getChangeSources(active=False)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(
            sorted(cslist),
            sorted([
                changesources.ChangeSourceModel(id=87, name='lame_source'),
            ]),
        )

    async def test_getChangeSources_inactive_masterid(self) -> None:
        """getChangeSources returns (active changesources, given masters)"""
        await self.db.insert_test_data([self.cs42, self.master13, self.cs42master13, self.cs87])
        cslist = await self.db.changesources.getChangeSources(active=False, masterid=13)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(sorted(cslist), [])

        cslist = await self.db.changesources.getChangeSources(active=False, masterid=14)

        for cs in cslist:
            self.assertIsInstance(cs, changesources.ChangeSourceModel)

        self.assertEqual(sorted(cslist), [])  # always returns [] by spec!
