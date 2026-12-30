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

import json
import os
import textwrap
from typing import Any
from typing import Callable
from unittest import mock

from autobahn.wamp.exception import TransportLost
from autobahn.wamp.types import SubscribeOptions
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.mq import wamp
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.wamp import connector


class FakeEventDetails:
    def __init__(self, topic: str) -> None:
        self.topic = topic


class ComparableSubscribeOptions(SubscribeOptions):
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SubscribeOptions):
            return False
        return self.match == other.match

    __repr__ = SubscribeOptions.__str__
    __hash__ = SubscribeOptions.__hash__


class FakeSubscription:
    def __init__(self) -> None:
        self.exception_on_unsubscribe: type[Exception] | None = None

    def unsubscribe(self) -> None:
        if self.exception_on_unsubscribe is not None:
            raise self.exception_on_unsubscribe()


class TestException(Exception):
    pass


class FakeWampConnector:
    # a fake wamp connector with only one queue
    def __init__(self) -> None:
        self.subscriptions: list[FakeSubscription] = []
        self.topic: str = ""

    def topic_match(self, topic: str) -> bool:
        topic_parts = topic.split(".")
        owntopic = self.topic.split(".")
        if len(topic_parts) != len(owntopic):
            return False
        for i, itopic in enumerate(topic_parts):
            if owntopic[i] != "" and itopic != owntopic[i]:
                return False
        return True

    def subscribe(
        self,
        callback: Callable[..., Any],
        topic: str | None = None,
        options: SubscribeOptions | None = None,
    ) -> FakeSubscription:
        # record the topic, and to make sure subsequent publish
        # are correct
        self.topic = topic or ""
        # we record the qref_cb
        self.qref_cb = callback

        subs = FakeSubscription()
        self.subscriptions.append(subs)
        return subs

    def publish(self, topic: str, data: Any, options: Any = None) -> None:
        # make sure the topic is compatible with what was subscribed
        assert self.topic_match(topic)
        self.last_data = data
        details = FakeEventDetails(topic=topic)
        self.qref_cb(json.loads(json.dumps(data)), details=details)


class TopicMatch(unittest.TestCase):
    # test unit tests

    def test_topic_match(self) -> None:
        matches = [
            ("a.b.c", "a.b.c"),
            ("a..c", "a.c.c"),
            ("a.b.", "a.b.c"),
            (".b.", "a.b.c"),
        ]
        for i, j in matches:
            w = FakeWampConnector()
            w.topic = i
            self.assertTrue(w.topic_match(j))

    def test_topic_not_match(self) -> None:
        matches = [
            ("a.b.c", "a.b.d"),
            ("a..c", "a.b.d"),
            ("a.b.", "a.c.c"),
            (".b.", "a.a.c"),
        ]
        for i, j in matches:
            w = FakeWampConnector()
            w.topic = i
            self.assertFalse(w.topic_match(j))


class WampMQ(TestReactorMixin, unittest.TestCase):
    """
    Stimulate the code with a fake wamp router:
    A router which only accepts one subscriber on one topic
    """

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.master.wamp = FakeWampConnector()  # type: ignore[attr-defined]
        self.mq = wamp.WampMQ()
        await self.mq.setServiceParent(self.master)
        self.mq.startService()

        async def cleanup() -> None:
            if self.mq.running:
                await self.mq.stopService()

        self.addCleanup(cleanup)

    async def test_startConsuming_basic(self) -> None:
        self.master.wamp.subscribe = mock.Mock()  # type: ignore[attr-defined]
        await self.mq.startConsuming(None, ('a', 'b'))  # type: ignore[arg-type]
        options = ComparableSubscribeOptions(details_arg='details')
        self.master.wamp.subscribe.assert_called_with(  # type: ignore[attr-defined]
            mock.ANY, 'org.buildbot.mq.a.b', options=options
        )

    async def test_startConsuming_wildcard(self) -> None:
        self.master.wamp.subscribe = mock.Mock()  # type: ignore[attr-defined]
        await self.mq.startConsuming(None, ('a', None))  # type: ignore[arg-type]
        options = ComparableSubscribeOptions(match="wildcard", details_arg='details')
        self.master.wamp.subscribe.assert_called_with(  # type: ignore[attr-defined]
            mock.ANY, 'org.buildbot.mq.a.', options=options
        )

    async def test_forward_data(self) -> None:
        callback = mock.Mock()
        await self.mq.startConsuming(callback, ('a', 'b'))
        # _produce returns a deferred
        self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type, unused-awaitable]
        # calling produce should eventually call the callback with decoding of
        # topic
        callback.assert_called_with(('a', 'b'), 'foo')
        self.assertEqual(self.master.wamp.last_data, 'foo')  # type: ignore[attr-defined]

    async def test_unsubscribe_ignores_transport_lost(self) -> None:
        callback = mock.Mock()
        consumer = await self.mq.startConsuming(callback, ('a', 'b'))

        self.assertEqual(len(self.master.wamp.subscriptions), 1)  # type: ignore[attr-defined]
        self.master.wamp.subscriptions[0].exception_on_unsubscribe = TransportLost  # type: ignore[attr-defined]

        await consumer.stopConsuming()

    async def test_unsubscribe_logs_exceptions(self) -> None:
        callback = mock.Mock()
        consumer = await self.mq.startConsuming(callback, ('a', 'b'))

        self.assertEqual(len(self.master.wamp.subscriptions), 1)  # type: ignore[attr-defined]
        self.master.wamp.subscriptions[0].exception_on_unsubscribe = TestException  # type: ignore[attr-defined]

        await consumer.stopConsuming()

        self.assertEqual(len(self.flushLoggedErrors(TestException)), 1)

    async def test_forward_data_wildcard(self) -> None:
        callback = mock.Mock()
        await self.mq.startConsuming(callback, ('a', None))
        # _produce returns a deferred
        self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type, unused-awaitable]
        # calling produce should eventually call the callback with decoding of
        # topic
        callback.assert_called_with(('a', 'b'), 'foo')
        self.assertEqual(self.master.wamp.last_data, 'foo')  # type: ignore[attr-defined]

    async def test_waits_for_called_callback(self) -> None:
        def callback(_: Any, __: Any) -> defer.Deferred[None]:
            return defer.succeed(None)

        await self.mq.startConsuming(callback, ('a', None))
        self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type, unused-awaitable]
        self.assertEqual(self.master.wamp.last_data, 'foo')  # type: ignore[attr-defined]

        d = self.mq.stopService()
        self.assertTrue(d.called)

    async def test_waits_for_non_called_callback(self) -> None:
        d1: defer.Deferred[None] = defer.Deferred()

        def callback(_: Any, __: Any) -> defer.Deferred[None]:
            return d1

        await self.mq.startConsuming(callback, ('a', None))
        self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type, unused-awaitable]
        self.assertEqual(self.master.wamp.last_data, 'foo')  # type: ignore[attr-defined]

        d = self.mq.stopService()
        self.assertFalse(d.called)
        d1.callback(None)
        self.assertTrue(d.called)


class FakeConfig:
    mq = {"type": 'wamp', "router_url": 'wss://foo', "realm": 'realm1'}


class WampMQReal(TestReactorMixin, unittest.TestCase):
    """
    Tests a little bit more painful to run, but which involve real communication with
    a wamp router
    """

    HOW_TO_RUN = textwrap.dedent("""\
        define WAMP_ROUTER_URL to a wamp router to run this test
        > crossbar init
        > crossbar start &
        > export WAMP_ROUTER_URL=ws://localhost:8080/ws
        > trial buildbot.unit.test_mq_wamp""")

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        if "WAMP_ROUTER_URL" not in os.environ:
            raise unittest.SkipTest(self.HOW_TO_RUN)
        self.master = await fakemaster.make_master(self)
        self.mq = wamp.WampMQ()
        await self.mq.setServiceParent(self.master)
        self.connector = self.master.wamp = connector.WampConnector()  # type: ignore[attr-defined]
        await self.connector.setServiceParent(self.master)

        await self.master.startService()
        self.addCleanup(self.master.stopService)

        config = FakeConfig()
        config.mq['router_url'] = os.environ["WAMP_ROUTER_URL"]
        await self.connector.reconfigServiceWithBuildbotConfig(config)

    async def test_forward_data(self) -> None:
        d: defer.Deferred[None] = defer.Deferred()
        callback = mock.Mock(side_effect=lambda *a, **kw: d.callback(None))
        await self.mq.startConsuming(callback, ('a', 'b'))
        # _produce returns a deferred
        await self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type]
        # calling produce should eventually call the callback with decoding of
        # topic
        await d
        callback.assert_called_with(('a', 'b'), 'foo')

    async def test_forward_data_wildcard(self) -> None:
        d: defer.Deferred[None] = defer.Deferred()
        callback = mock.Mock(side_effect=lambda *a, **kw: d.callback(None))
        await self.mq.startConsuming(callback, ('a', None))
        # _produce returns a deferred
        await self.mq._produce(('a', 'b'), 'foo')  # type: ignore[arg-type]
        # calling produce should eventually call the callback with decoding of
        # topic
        await d
        callback.assert_called_with(('a', 'b'), 'foo')
