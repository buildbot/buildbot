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

import datetime
import json
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.test.reactor import TestReactorMixin
from buildbot.test.unit.data import test_changes
from buildbot.test.util import www
from buildbot.util import bytes2unicode
from buildbot.util import datetime2epoch
from buildbot.util import unicode2bytes
from buildbot.www import sse
from buildbot.www.authz import Authz
from buildbot.www.authz.endpointmatchers import AnyEndpointMatcher
from buildbot.www.authz.roles import RolesFromUsername

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class EventResource(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = master = yield self.make_master(url=b'h:/a/b/')  # type: ignore[arg-type]
        master.www.authz = master.authz
        self.sse = sse.EventResource(master)

    def test_simpleapi(self) -> None:
        _ = self.render_resource(self.sse, b'/changes/*/*')
        self.readUUID(self.request)
        self.assertReceivesChangeNewMessage(self.request)
        self.assertEqual(self.request.finished, False)

    def test_listen(self) -> None:
        _ = self.render_resource(self.sse, b'/listen/changes/*/*')
        self.readUUID(self.request)
        self.assertReceivesChangeNewMessage(self.request)
        self.assertEqual(self.request.finished, False)

    async def test_listen_add_then_close(self) -> None:
        _ = self.render_resource(self.sse, b'/listen')
        request = self.request
        self.request = None  # type: ignore[assignment]
        uuid = self.readUUID(request)
        await self.render_resource(self.sse, b'/add/' + unicode2bytes(uuid) + b"/changes/*/*")
        self.assertReceivesChangeNewMessage(request)
        self.assertEqual(self.request.finished, True)
        self.assertEqual(request.finished, False)
        request.finish()  # fake close connection on client side
        with self.assertRaises(AssertionError):
            self.assertReceivesChangeNewMessage(request)

    async def test_listen_add_then_remove(self) -> None:
        _ = self.render_resource(self.sse, b'/listen')
        request = self.request
        uuid = self.readUUID(request)
        await self.render_resource(self.sse, b'/add/' + unicode2bytes(uuid) + b"/changes/*/*")
        self.assertReceivesChangeNewMessage(request)
        self.assertEqual(request.finished, False)
        await self.render_resource(self.sse, b'/remove/' + unicode2bytes(uuid) + b"/changes/*/*")
        with self.assertRaises(AssertionError):
            self.assertReceivesChangeNewMessage(request)

    async def test_listen_add_nouuid(self) -> None:
        _ = self.render_resource(self.sse, b'/listen')
        request = self.request
        self.readUUID(request)
        await self.render_resource(self.sse, b'/add/')
        self.assertEqual(self.request.finished, True)
        self.assertEqual(self.request.responseCode, 400)
        self.assertIn(b"need uuid", self.request.written)

    async def test_listen_add_baduuid(self) -> None:
        _ = self.render_resource(self.sse, b'/listen')
        request = self.request
        self.readUUID(request)
        await self.render_resource(self.sse, b'/add/foo')
        self.assertEqual(self.request.finished, True)
        self.assertEqual(self.request.responseCode, 400)
        self.assertIn(b"unknown uuid", self.request.written)

    def only_allow_admins(self) -> None:
        self.master.www.authz = Authz(
            allowRules=[AnyEndpointMatcher(role='admins')],
            roleMatchers=[RolesFromUsername(roles=['admins'], usernames=['admin'])],
        )
        self.master.www.authz.setMaster(self.master)

    async def assert_forbidden(self, path: bytes) -> None:
        await self.render_resource(self.sse, path)
        self.assertEqual(self.request.finished, True)
        self.assertEqual(self.request.responseCode, 403)
        self.assertEqual(self.request.written, b"Forbidden")

    async def test_listen_not_allowed(self) -> None:
        self.only_allow_admins()
        for user_info in ({'anonymous': True}, {'username': 'viewer'}):
            self.master.session.user_info = user_info
            for path in (b'/listen', b'/listen/changes/*/*', b'/changes/*/*'):
                await self.assert_forbidden(path)
        self.assertEqual(self.sse.consumers, {})
        self.assertEqual(self.master.mq.qrefs, [])

    async def test_add_and_remove_not_allowed(self) -> None:
        self.only_allow_admins()
        self.master.session.user_info = {'username': 'admin'}
        _ = self.render_resource(self.sse, b'/listen/changes/*/*')
        request = self.request
        uuid = unicode2bytes(self.readUUID(request))

        self.master.session.user_info = {'anonymous': True}
        await self.assert_forbidden(b'/add/' + uuid + b'/builds/*/*')
        await self.assert_forbidden(b'/remove/' + uuid + b'/changes/*/*')
        self.assertReceivesChangeNewMessage(request)
        self.assertEqual(len(self.master.mq.qrefs), 1)

    def test_listen_allowed(self) -> None:
        self.only_allow_admins()
        self.master.session.user_info = {'username': 'admin'}
        _ = self.render_resource(self.sse, b'/listen/changes/*/*')
        self.readUUID(self.request)
        self.assertReceivesChangeNewMessage(self.request)
        self.assertEqual(self.request.finished, False)

    def test_client_disconnects_during_access_check(self) -> None:
        access_check: defer.Deferred[None] = defer.Deferred()
        self.master.www.authz = mock.Mock(spec=Authz, unsafe=True)
        self.master.www.authz.assertUserAllowed = mock.Mock(return_value=access_check)
        _ = self.render_resource(self.sse, b'/listen/changes/*/*')
        self.request.channel = None
        access_check.callback(None)
        self.assertEqual(self.request.written, b"")
        self.assertEqual(self.sse.consumers, {})
        self.assertEqual(self.master.mq.qrefs, [])

    def readEvent(self, request: Any) -> dict[bytes, bytes]:
        kw: dict[bytes, bytes] = {}
        hasEmptyLine = False
        for line in request.written.splitlines():
            if line.find(b":") > 0:
                k, v = line.split(b": ", 1)
                self.assertTrue(k not in kw, k + b" in " + unicode2bytes(str(kw)))
                kw[k] = v
            else:
                self.assertEqual(line, b"")
                hasEmptyLine = True
        request.written = b""
        self.assertTrue(hasEmptyLine)
        return kw

    def readUUID(self, request: Any) -> bytes:
        kw = self.readEvent(request)
        self.assertEqual(kw[b"event"], b"handshake")
        return kw[b"data"]

    def assertReceivesChangeNewMessage(self, request: Any) -> None:
        self.master.mq.callConsumer(("changes", "500", "new"), test_changes.Change.changeEvent)
        kw = self.readEvent(request)
        self.assertEqual(kw[b"event"], b"event")
        msg = json.loads(bytes2unicode(kw[b"data"]))
        self.assertEqual(msg["key"], ['changes', '500', 'new'])
        self.assertEqual(
            msg["message"],
            json.loads(json.dumps(test_changes.Change.changeEvent, default=self._toJson)),
        )

    def _toJson(self, obj: object) -> int | None:
        if isinstance(obj, datetime.datetime):
            return datetime2epoch(obj)
        return None
