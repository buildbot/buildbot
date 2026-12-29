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

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.test.reactor import TestReactorMixin
from buildbot.test.unit.data import test_changes
from buildbot.test.util import www
from buildbot.util import bytes2unicode
from buildbot.util import datetime2epoch
from buildbot.util import unicode2bytes
from buildbot.www import sse

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class EventResource(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = master = yield self.make_master(url=b'h:/a/b/')  # type: ignore[arg-type]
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
