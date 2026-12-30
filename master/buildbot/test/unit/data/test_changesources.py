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

from buildbot.data import changesources
from buildbot.db.changesources import ChangeSourceAlreadyClaimedError
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import endpoint
from buildbot.test.util import interfaces


class ChangeSourceEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = changesources.ChangeSourceEndpoint
    resourceTypeClass = changesources.ChangeSource

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()

        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.Master(id=33, active=1),
            fakedb.ChangeSource(id=13, name='some:changesource'),
            fakedb.ChangeSource(id=14, name='other:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=14, masterid=22),
            fakedb.ChangeSource(id=15, name='another:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=15, masterid=33),
        ])

    async def test_get_existing(self) -> None:
        """get an existing changesource by id"""
        changesource = await self.callGet(('changesources', 14))

        self.validateData(changesource)
        self.assertEqual(changesource['name'], 'other:changesource')

    async def test_get_no_master(self) -> None:
        """get a changesource with no master"""
        changesource = await self.callGet(('changesources', 13))

        self.validateData(changesource)
        self.assertEqual(changesource['master'], None)

    async def test_get_masterid_existing(self) -> None:
        """get an existing changesource by id on certain master"""
        changesource = await self.callGet(('masters', 22, 'changesources', 14))

        self.validateData(changesource)
        self.assertEqual(changesource['name'], 'other:changesource')

    async def test_get_masterid_no_match(self) -> None:
        """get an existing changesource by id on the wrong master"""
        changesource = await self.callGet(('masters', 33, 'changesources', 13))

        self.assertEqual(changesource, None)

    async def test_get_masterid_missing(self) -> None:
        """get an existing changesource by id on an invalid master"""
        changesource = await self.callGet(('masters', 25, 'changesources', 13))

        self.assertEqual(changesource, None)

    async def test_get_missing(self) -> None:
        """get an invalid changesource by id"""
        changesource = await self.callGet(('changesources', 99))

        self.assertEqual(changesource, None)


class ChangeSourcesEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = changesources.ChangeSourcesEndpoint
    resourceTypeClass = changesources.ChangeSource

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.Master(id=33, active=1),
            fakedb.ChangeSource(id=13, name='some:changesource'),
            fakedb.ChangeSource(id=14, name='other:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=14, masterid=22),
            fakedb.ChangeSource(id=15, name='another:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=15, masterid=33),
            fakedb.ChangeSource(id=16, name='wholenother:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=16, masterid=33),
        ])

    async def test_get(self) -> None:
        changesources = await self.callGet(('changesources',))

        for cs in changesources:
            self.validateData(cs)

        self.assertEqual(sorted([m['changesourceid'] for m in changesources]), [13, 14, 15, 16])

    async def test_get_masterid(self) -> None:
        changesources = await self.callGet(('masters', 33, 'changesources'))

        for cs in changesources:
            self.validateData(cs)

        self.assertEqual(sorted([m['changesourceid'] for m in changesources]), [15, 16])

    async def test_get_masterid_missing(self) -> None:
        changesources = await self.callGet(('masters', 23, 'changesources'))

        self.assertEqual(changesources, [])


class ChangeSource(TestReactorMixin, interfaces.InterfaceTests, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantMq=True, wantDb=True, wantData=True)
        self.rtype = changesources.ChangeSource(self.master)  # type: ignore[arg-type]

    def test_signature_findChangeSourceId(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.findChangeSourceId,  # fake
            self.rtype.findChangeSourceId,
        )  # real
        def findChangeSourceId(self: object, name: str) -> None:
            pass

    async def test_findChangeSourceId(self) -> None:
        self.master.db.changesources.findChangeSourceId = mock.Mock(return_value=defer.succeed(10))  # type: ignore[method-assign]
        self.assertEqual(await self.rtype.findChangeSourceId('cs'), 10)
        self.master.db.changesources.findChangeSourceId.assert_called_with('cs')

    def test_signature_trySetChangeSourceMaster(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.trySetChangeSourceMaster,  # fake
            self.rtype.trySetChangeSourceMaster,
        )  # real
        def trySetChangeSourceMaster(self: object, changesourceid: int, masterid: int) -> None:
            pass

    async def test_trySetChangeSourceMaster_succeeds(self) -> None:
        self.master.db.changesources.setChangeSourceMaster = mock.Mock(  # type: ignore[method-assign]
            return_value=defer.succeed(None)
        )
        await self.rtype.trySetChangeSourceMaster(10, 20)
        self.master.db.changesources.setChangeSourceMaster.assert_called_with(10, 20)

    async def test_trySetChangeSourceMaster_fails(self) -> None:
        d = defer.fail(failure.Failure(ChangeSourceAlreadyClaimedError('oh noes')))

        self.master.db.changesources.setChangeSourceMaster = mock.Mock(return_value=d)  # type: ignore[method-assign]
        result = await self.rtype.trySetChangeSourceMaster(10, 20)

        self.assertFalse(result)

    async def test_trySetChangeSourceMaster_raisesOddException(self) -> None:
        d = defer.fail(failure.Failure(RuntimeError('oh noes')))

        self.master.db.changesources.setChangeSourceMaster = mock.Mock(return_value=d)  # type: ignore[method-assign]

        try:
            await self.rtype.trySetChangeSourceMaster(10, 20)
        except RuntimeError:
            pass
        else:
            self.fail("The RuntimeError did not propagate")

    async def test__masterDeactivated(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.Master(id=22, active=0),
            fakedb.ChangeSource(id=13, name='some:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=13, masterid=22),
            fakedb.ChangeSource(id=14, name='other:changesource'),
            fakedb.ChangeSourceMaster(changesourceid=14, masterid=22),
        ])
        await self.rtype._masterDeactivated(22)
        self.assertIsNone(await self.master.db.changesources.get_change_source_master(13))
        self.assertIsNone(await self.master.db.changesources.get_change_source_master(14))
