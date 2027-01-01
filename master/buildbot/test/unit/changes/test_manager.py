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
from typing import cast
from unittest import mock

from twisted.trial import unittest

from buildbot.changes import base
from buildbot.changes import manager
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin

if TYPE_CHECKING:
    from collections.abc import Generator


class TestChangeManager(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantData=True)
        self.cm = manager.ChangeManager()

        await self.master.startService()
        self.addCleanup(self.master.stopService)

        await self.cm.setServiceParent(self.master)
        self.new_config = mock.Mock()

    def make_sources(
        self, n: int, klass: type[base.ChangeSource] = base.ChangeSource, **kwargs: Any
    ) -> Generator[base.ChangeSource, None, None]:
        for i in range(n):
            src = klass(name=f'ChangeSource {i}', **kwargs)
            yield src

    async def test_reconfigService_add(self) -> None:
        src1, src2 = self.make_sources(2)
        await src1.setServiceParent(self.cm)
        self.new_config.change_sources = [src1, src2]

        await self.cm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(src2.parent, self.cm)
        self.assertIdentical(src2.master, self.master)

    async def test_reconfigService_remove(self) -> None:
        (src1,) = self.make_sources(1)
        await src1.setServiceParent(self.cm)
        self.new_config.change_sources = []

        self.assertTrue(src1.running)
        await self.cm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertFalse(src1.running)

    async def test_reconfigService_change_reconfigurable(self) -> None:
        (src1,) = self.make_sources(1, base.ReconfigurablePollingChangeSource, pollInterval=1)
        await src1.setServiceParent(self.cm)

        (src2,) = self.make_sources(1, base.ReconfigurablePollingChangeSource, pollInterval=2)

        self.new_config.change_sources = [src2]

        self.assertTrue(src1.running)
        self.assertEqual(cast(base.ReconfigurablePollingChangeSource, src1).pollInterval, 1)
        await self.cm.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertTrue(src1.running)
        self.assertFalse(src2.running)
        self.assertEqual(cast(base.ReconfigurablePollingChangeSource, src1).pollInterval, 2)
