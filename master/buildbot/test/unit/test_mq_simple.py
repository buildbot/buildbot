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
from twisted.trial import unittest

from buildbot.mq import simple
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin


class SimpleMQ(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.mq = simple.SimpleMQ()
        await self.mq.setServiceParent(self.master)
        self.mq.startService()

        async def cleanup() -> None:
            if self.mq.running:
                await self.mq.stopService()

        self.addCleanup(cleanup)

    async def test_forward_data(self) -> None:
        callback = mock.Mock()
        await self.mq.startConsuming(callback, ('a', 'b'))
        # _produce returns a deferred
        self.mq.produce(('a', 'b'), 'foo')  # type: ignore[arg-type]
        # calling produce should eventually call the callback with decoding of
        # topic
        callback.assert_called_with(('a', 'b'), 'foo')

    async def test_forward_data_wildcard(self) -> None:
        callback = mock.Mock()
        await self.mq.startConsuming(callback, ('a', None))
        # _produce returns a deferred
        self.mq.produce(('a', 'b'), 'foo')  # type: ignore[arg-type]
        # calling produce should eventually call the callback with decoding of
        # topic
        callback.assert_called_with(('a', 'b'), 'foo')

    async def test_waits_for_called_callback(self) -> None:
        def callback(_: object, __: object) -> defer.Deferred[None]:
            return defer.succeed(None)

        await self.mq.startConsuming(callback, ('a', None))
        self.mq.produce(('a', 'b'), 'foo')  # type: ignore[arg-type]

        d = self.mq.stopService()
        self.assertTrue(d.called)

    async def test_waits_for_non_called_callback(self) -> None:
        d1: defer.Deferred[None] = defer.Deferred()

        def callback(_: object, __: object) -> defer.Deferred[None]:
            return d1

        await self.mq.startConsuming(callback, ('a', None))
        self.mq.produce(('a', 'b'), 'foo')  # type: ignore[arg-type]

        d = self.mq.stopService()
        self.assertFalse(d.called)
        d1.callback(None)
        self.assertTrue(d.called)
