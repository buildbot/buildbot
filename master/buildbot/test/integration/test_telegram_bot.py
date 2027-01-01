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
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from twisted.internet import defer
from twisted.internet import reactor
from twisted.trial import unittest
from twisted.web import client
from twisted.web.http_headers import Headers
from twisted.web.iweb import IBodyProducer
from zope.interface import implementer

from buildbot.data import connector as dataconnector
from buildbot.mq import connector as mqconnector
from buildbot.reporters import telegram
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.fake import httpclientservice as fakehttpclientservice
from buildbot.test.util import dirs
from buildbot.test.util import www
from buildbot.util import bytes2unicode
from buildbot.util import unicode2bytes
from buildbot.www import auth
from buildbot.www import authz
from buildbot.www import service as wwwservice

if TYPE_CHECKING:
    from twisted.internet.interfaces import IConsumer


@implementer(IBodyProducer)
class BytesProducer:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.length = len(body)

    def resumeProducing(self) -> None:
        raise NotImplementedError()

    def startProducing(self, consumer: IConsumer) -> defer.Deferred[None]:
        consumer.write(self.body)
        return defer.succeed(None)

    def pauseProducing(self) -> None:
        pass

    def stopProducing(self) -> None:
        pass


class TelegramBot(www.RequiresWwwMixin, dirs.DirsMixin, unittest.TestCase):
    master = None

    _commands = [
        {'command': command, 'description': doc}
        for command, doc in telegram.TelegramContact.get_commands()
    ]

    async def setup_http_service(self, bot_token: str) -> None:
        base_url = "https://api.telegram.org/bot" + bot_token
        self.http = await fakehttpclientservice.HTTPClientService.getService(
            self.master, self, base_url
        )

    def expect_telegram_requests(self, bot_token: str) -> None:
        self.http.expect(
            "post", "/getMe", content_json={'ok': 1, 'result': {'username': 'testbot'}}
        )
        self.http.expect(
            "post", "/setMyCommands", json={'commands': self._commands}, content_json={'ok': 1}
        )
        if bot_token == 'poll':
            self.http.expect("post", "/deleteWebhook", content_json={'ok': 1})
        else:
            self.http.expect(
                "post",
                "/setWebhook",
                json={'url': bytes2unicode(self.bot_url)},
                content_json={'ok': 1},
            )

    async def setUp(self) -> None:  # type: ignore[override]
        self.setUpDirs('basedir')
        master = await fakemaster.make_master(
            self, wantDb=True, sqlite_memory=False, wantRealReactor=True, auto_shutdown=False
        )

        master.data = dataconnector.DataConnector()  # type: ignore[assignment]
        await master.data.setServiceParent(master)

        master.config.mq = {"type": 'simple'}
        master.mq = mqconnector.MQConnector()  # type: ignore[assignment]
        await master.mq.setServiceParent(master)
        await master.mq.setup()
        await master.mq.startService()

        master.config.www = {
            "port": 'tcp:0:interface=127.0.0.1',
            "debug": True,
            "auth": auth.NoAuth(),
            "authz": authz.Authz(),
            "avatar_methods": [],
            "logfileName": 'http.log',
        }
        master.www = wwwservice.WWWService()  # type: ignore[assignment]
        await master.www.setServiceParent(master)
        await master.www.startService()
        await master.www.reconfigServiceWithBuildbotConfig(master.config)
        session = mock.Mock()
        session.uid = "0"
        master.www.site.sessionFactory = mock.Mock(return_value=session)

        # now that we have a port, construct the real URL and insert it into
        # the config.  The second reconfig isn't really required, but doesn't
        # hurt.
        self.url = f'http://127.0.0.1:{master.www.getPortnum()}/'
        self.url = unicode2bytes(self.url)  # type: ignore[assignment]
        master.config.buildbotURL = self.url
        await master.www.reconfigServiceWithBuildbotConfig(master.config)

        self.master = master

        self.agent = client.Agent(reactor)

        self.bot_url = self.url + b"telegram12345:secret"  # type: ignore[operator]
        await self.setup_http_service('12345:secret')
        self.expect_telegram_requests('12345:secret')

        # create a telegram bot service
        tb = master.config.services['TelegramBot'] = telegram.TelegramBot(
            bot_token='12345:secret', useWebhook=True, chat_ids=[-123456], notify_events=['worker']
        )
        await tb.setServiceParent(self.master)

        await tb.startService()

        self.sent_messages: list[tuple[int, str]] = []

        def send_message(chat: int, message: str, **kwargs: Any) -> None:
            self.sent_messages.append((chat, message))

        tb.bot.send_message = send_message  # type: ignore[method-assign, union-attr]

        async def cleanup() -> None:
            if self.master:
                await self.master.www.stopService()
                await self.master.mq.stopService()
                await self.master.test_shutdown()

        self.addCleanup(cleanup)

    async def testWebhook(self) -> None:
        payload = unicode2bytes(
            json.dumps({
                "update_id": 12345,
                "message": {
                    "message_id": 123,
                    "from": {
                        "id": 123456789,
                        "first_name": "Alice",
                    },
                    "chat": {"id": -12345678, "title": "Wonderlands", "type": "group"},
                    "date": 1566688888,
                    "text": "/getid",
                },
            })
        )

        pg = await self.agent.request(
            b'POST',
            self.bot_url,  # type: ignore[arg-type]
            Headers({'Content-Type': ['application/json']}),
            BytesProducer(payload),
        )
        self.assertEqual(
            pg.code, 202, f"did not get 202 response for '{bytes2unicode(self.bot_url)}'"
        )
        self.assertIn('123456789', self.sent_messages[0][1])
        self.assertIn('-12345678', self.sent_messages[1][1])

    async def testReconfig(self) -> None:
        # initial config and reconfig will issue requests twice
        self.expect_telegram_requests('12345:secret')

        tb = self.master.config.services['TelegramBot']  # type: ignore[union-attr]
        await tb.reconfigService(
            bot_token='12345:secret',
            useWebhook=True,
            chat_ids=[-123456],
            notify_events=['problem'],
        )

    async def testLoadState(self) -> None:
        tboid = await self.master.db.state.getObjectId(  # type: ignore[union-attr]
            'testbot', 'buildbot.reporters.telegram.TelegramWebhookBot'
        )
        await self.master.db.insert_test_data([  # type: ignore[union-attr]
            fakedb.ObjectState(
                objectid=tboid,
                name='notify_events',
                value_json='[[123456789, ["started", "finished"]]]',
            ),
            fakedb.ObjectState(
                objectid=tboid, name='missing_workers', value_json='[[123456789, [12]]]'
            ),
        ])

        tb = self.master.config.services['TelegramBot']  # type: ignore[union-attr]
        await tb.bot.loadState()
        c = tb.bot.getContact({'id': 123456789}, {'id': 123456789})
        self.assertEqual(c.channel.notify_events, {'started', 'finished'})
        self.assertEqual(c.channel.missing_workers, {12})

    async def testSaveState(self) -> None:
        tb = self.master.config.services['TelegramBot']  # type: ignore[union-attr]
        tboid = await self.master.db.state.getObjectId(  # type: ignore[union-attr]
            'testbot', 'buildbot.reporters.telegram.TelegramWebhookBot'
        )

        notify_events = await self.master.db.state.getState(tboid, 'notify_events', ())  # type: ignore[union-attr]
        missing_workers = await self.master.db.state.getState(tboid, 'missing_workers', ())  # type: ignore[union-attr]
        self.assertNotIn([99, ['cancelled']], notify_events)
        self.assertNotIn([99, [13]], missing_workers)

        tb.bot.getChannel(98)  # this channel should not be saved
        c = tb.bot.getChannel(99)
        self.assertIn(98, tb.bot.channels)
        self.assertIn(99, tb.bot.channels)

        c.notify_events = {'cancelled'}
        c.missing_workers = {13}
        await tb.bot.saveNotifyEvents()
        await tb.bot.saveMissingWorkers()

        notify_events = await self.master.db.state.getState(tboid, 'notify_events', ())  # type: ignore[union-attr]
        missing_workers = await self.master.db.state.getState(tboid, 'missing_workers', ())  # type: ignore[union-attr]
        self.assertNotIn(98, (c for c, _ in notify_events))
        self.assertIn([99, ['cancelled']], notify_events)
        self.assertIn([99, [13]], missing_workers)

    async def testMissingWorker(self) -> None:
        await self.master.db.insert_test_data([fakedb.Worker(id=1, name='local1')])  # type: ignore[union-attr]

        tb = self.master.config.services['TelegramBot']  # type: ignore[union-attr]
        channel = tb.bot.getChannel(-123456)
        self.assertEqual(channel.notify_events, {'worker'})

        await self.master.data.updates.workerMissing(  # type: ignore[union-attr]
            workerid=1,
            masterid=self.master.masterid,  # type: ignore[union-attr]
            last_connection='long time ago',
            notify=['admin@worker.org'],
        )
        self.assertEqual(
            self.sent_messages[0][1],
            "Worker `local1` is missing. It was seen last on long time ago.",
        )

        await self.master.data.updates.workerConnected(  # type: ignore[union-attr]
            workerid=1,
            masterid=self.master.masterid,  # type: ignore[union-attr]
            workerinfo={},
        )
        self.assertEqual(self.sent_messages[1][1], "Worker `local1` is back online.")
