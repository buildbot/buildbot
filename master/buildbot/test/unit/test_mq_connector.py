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
from typing import Callable
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.mq import base
from buildbot.mq import connector
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.util import service


class FakeMQ(service.ReconfigurableServiceMixin, base.MQBase):
    new_config: Any = "not_called"

    def reconfigServiceWithBuildbotConfig(self, new_config: Any) -> defer.Deferred[None]:
        self.new_config = new_config
        return defer.succeed(None)

    def produce(self, routingKey: tuple[str, ...], data: dict[str, Any]) -> None:
        pass

    def startConsuming(
        self,
        callback: Callable[..., Any],
        filter: tuple[str | None, ...],
        persistent_name: str | None = None,
    ) -> defer.Deferred[base.QueueRef]:
        return defer.succeed(None)  # type: ignore[arg-type]


class MQConnector(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.mqconfig = self.master.config.mq = {}
        self.conn = connector.MQConnector()
        await self.conn.setServiceParent(self.master)

    def patchFakeMQ(self, name: str = 'fake') -> None:
        self.patch(
            connector.MQConnector,
            'classes',
            {
                name: {'class': 'buildbot.test.unit.test_mq_connector.FakeMQ'},
            },
        )

    async def test_setup_unknown_type(self) -> None:
        self.mqconfig['type'] = 'unknown'
        with self.assertRaises(AssertionError):
            await self.conn.setup()

    async def test_setup_simple_type(self) -> None:
        self.patchFakeMQ(name='simple')
        self.mqconfig['type'] = 'simple'
        await self.conn.setup()
        assert isinstance(self.conn.impl, FakeMQ)
        self.assertEqual(self.conn.impl.produce, self.conn.produce)
        self.assertEqual(self.conn.impl.startConsuming, self.conn.startConsuming)

    async def test_reconfigServiceWithBuildbotConfig(self) -> None:
        self.patchFakeMQ()
        self.mqconfig['type'] = 'fake'
        await self.conn.setup()
        new_config = mock.Mock()
        new_config.mq = {"type": 'fake'}
        await self.conn.reconfigServiceWithBuildbotConfig(new_config)

        assert isinstance(self.conn.impl, FakeMQ)
        self.assertIdentical(self.conn.impl.new_config, new_config)

    async def test_reconfigService_change_type(self) -> None:
        self.patchFakeMQ()
        self.mqconfig['type'] = 'fake'
        await self.conn.setup()
        new_config = mock.Mock()
        new_config.mq = {"type": 'other'}
        try:
            await self.conn.reconfigServiceWithBuildbotConfig(new_config)
        except AssertionError:
            pass  # expected
        else:
            self.fail("should have failed")
