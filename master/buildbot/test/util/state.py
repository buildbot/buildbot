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

from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from typing import Any

    from twisted.trial import unittest

    from buildbot.test.fake import fakemaster

    _StateTestMixinBase = unittest.TestCase
else:
    _StateTestMixinBase = object


class StateTestMixin(_StateTestMixinBase):
    master: fakemaster.FakeMaster

    @async_to_deferred
    async def set_fake_state(self, object: Any, name: str, value: Any) -> None:
        objectid = await self.master.db.state.getObjectId(object.name, object.__class__.__name__)
        await self.master.db.state.setState(objectid, name, value)

    @async_to_deferred
    async def assert_state(self, objectid: int, **kwargs: Any) -> None:
        for k, v in kwargs.items():
            value = await self.master.db.state.getState(objectid, k)
            self.assertEqual(value, v, f"state for {k!r} is {v!r}")

    @async_to_deferred
    async def assert_state_by_class(self, name: str, class_name: str, **kwargs: Any) -> None:
        objectid = await self.master.db.state.getObjectId(name, class_name)
        await self.assert_state(objectid, **kwargs)
