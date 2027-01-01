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

from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.util.twisted import any_to_async
from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from twisted.internet import defer
    from twisted.trial import unittest

    _ChangeSourceMixinBase = unittest.TestCase
else:
    _ChangeSourceMixinBase = object


class ChangeSourceMixin(_ChangeSourceMixinBase):
    """
    This class is used for testing change sources, and handles a few things:

     - starting and stopping a ChangeSource service
     - a fake master with a data API implementation
    """

    changesource: Any = None
    started = False

    DUMMY_CHANGESOURCE_ID = 20
    OTHER_MASTER_ID = 93
    DEFAULT_NAME = "ChangeSource"

    @async_to_deferred
    async def setUpChangeSource(self, want_real_reactor: bool = False) -> None:
        "Set up the mixin - returns a deferred."
        self.master = await fakemaster.make_master(
            self, wantDb=True, wantData=True, wantRealReactor=want_real_reactor
        )

        await self.master.db.insert_test_data([
            fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
            fakedb.Master(id=self.OTHER_MASTER_ID, active=1),
            fakedb.ChangeSource(id=self.DUMMY_CHANGESOURCE_ID, name=self.DEFAULT_NAME),
        ])

        async def cleanup() -> None:
            if not self.started:
                return
            if self.changesource.running:
                await any_to_async(self.changesource.stopService())
            await any_to_async(self.changesource.disownServiceParent())

        self.addCleanup(cleanup)

    @async_to_deferred
    async def attachChangeSource(self, cs: Any) -> Any:
        self.changesource = cs
        await any_to_async(self.changesource.setServiceParent(self.master))
        await any_to_async(self.changesource.configureService())
        return cs

    def startChangeSource(self) -> defer.Deferred[None]:
        "start the change source as a service"
        self.started = True
        return self.changesource.startService()

    @async_to_deferred
    async def stopChangeSource(self) -> None:
        "stop the change source again; returns a deferred"
        await any_to_async(self.changesource.stopService())

        self.started = False

    @async_to_deferred
    async def setChangeSourceToMaster(self, otherMaster: int | None) -> Any:
        ret = await self.master.data.updates.trySetChangeSourceMaster(
            self.DUMMY_CHANGESOURCE_ID, otherMaster
        )
        return ret
