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

from twisted.trial import unittest

from buildbot.process.properties import Interpolate
from buildbot.process.results import SUCCESS
from buildbot.reporters.http import HttpStatusPush
from buildbot.test.fake import fakemaster
from buildbot.test.fake import httpclientservice as fakehttpclientservice
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.test.util.misc import BuildDictLookAlike
from buildbot.test.util.reporter import ReporterTestMixin


class TestHttpStatusPush(TestReactorMixin, ReporterTestMixin, ConfigErrorsMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.setup_reporter_test()
        self.master = await fakemaster.make_master(self, wantData=True, wantDb=True, wantMq=True)
        await self.master.startService()
        self.addCleanup(self.master.stopService)

    async def createReporter(
        self,
        auth: tuple[str, str] | None = ("username", "passwd"),
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> None:
        self._http = await fakehttpclientservice.HTTPClientService.getService(
            self.master,
            self,
            "serv",
            auth=auth,
            headers=headers,
            debug=None,
            verify=None,
            skipEncoding=False,
        )

        interpolated_auth = None
        if auth is not None:
            username, passwd = auth
            interpolated_passwd = Interpolate(passwd)
            interpolated_auth = (username, interpolated_passwd)

        self.sp = HttpStatusPush("serv", auth=interpolated_auth, headers=headers, **kwargs)
        await self.sp.setServiceParent(self.master)

    async def test_basic(self) -> None:
        await self.createReporter()
        self._http.expect("post", "", json=BuildDictLookAlike(complete=False))
        self._http.expect("post", "", json=BuildDictLookAlike(complete=True))
        build = await self.insert_build_new()
        await self.sp._got_event(('builds', 20, 'new'), build)  # type: ignore[arg-type]
        build['complete'] = True
        build['results'] = SUCCESS
        await self.sp._got_event(('builds', 20, 'finished'), build)  # type: ignore[arg-type]

    async def test_basic_noauth(self) -> None:
        await self.createReporter(auth=None)
        self._http.expect("post", "", json=BuildDictLookAlike(complete=False))
        self._http.expect("post", "", json=BuildDictLookAlike(complete=True))
        build = await self.insert_build_new()
        await self.sp._got_event(('builds', 20, 'new'), build)  # type: ignore[arg-type]
        build['complete'] = True
        build['results'] = SUCCESS
        await self.sp._got_event(('builds', 20, 'finished'), build)  # type: ignore[arg-type]

    async def test_header(self) -> None:
        await self.createReporter(headers={'Custom header': 'On'})
        self._http.expect("post", "", json=BuildDictLookAlike())
        build = await self.insert_build_finished(SUCCESS)
        await self.sp._got_event(('builds', 20, 'finished'), build)  # type: ignore[arg-type]

    async def http2XX(self, code: int, content: str) -> None:
        await self.createReporter()
        self._http.expect('post', '', code=code, content=content, json=BuildDictLookAlike())
        build = await self.insert_build_finished(SUCCESS)
        await self.sp._got_event(('builds', 20, 'finished'), build)  # type: ignore[arg-type]

    async def test_http200(self) -> None:
        await self.http2XX(code=200, content="OK")

    async def test_http201(self) -> None:  # e.g. GitHub returns 201
        await self.http2XX(code=201, content="Created")

    async def test_http202(self) -> None:
        await self.http2XX(code=202, content="Accepted")
