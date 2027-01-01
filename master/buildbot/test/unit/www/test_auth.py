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

from abc import ABC
from abc import abstractmethod
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from twisted.cred.checkers import InMemoryUsernamePasswordDatabaseDontUse
from twisted.cred.credentials import UsernamePassword
from twisted.cred.error import UnauthorizedLogin
from twisted.internet import defer
from twisted.trial import unittest
from twisted.web.error import Error
from twisted.web.guard import BasicCredentialFactory
from twisted.web.guard import HTTPAuthSessionWrapper
from twisted.web.resource import IResource

from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import www
from buildbot.util.twisted import async_to_deferred
from buildbot.www import auth

if TYPE_CHECKING:
    from twisted.web import server

    from buildbot.test.fake.fakemaster import FakeMaster


class AuthResourceMixin(ABC):
    @abstractmethod
    @async_to_deferred
    async def make_master(
        self, wantGraphql: bool = False, url: str | None = None, **kwargs: Any
    ) -> FakeMaster:
        pass

    async def setUpAuthResource(self) -> None:
        self.master = await self.make_master(url='h:/a/b/')
        self.auth = self.master.config.www['auth']
        self.master.www.auth = self.auth
        self.auth.master = self.master


class AuthRootResource(TestReactorMixin, www.WwwTestMixin, AuthResourceMixin, unittest.TestCase):
    async def setUp(self) -> Any:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpAuthResource()
        self.rsrc = auth.AuthRootResource(self.master)  # type: ignore[arg-type]

    def test_getChild_login(self) -> None:
        glr = mock.Mock(name='glr')
        self.master.www.auth.getLoginResource = glr
        child = self.rsrc.getChild(b'login', mock.Mock(name='req'))
        self.assertIdentical(child, glr())

    def test_getChild_logout(self) -> None:
        glr = mock.Mock(name='glr')
        self.master.www.auth.getLogoutResource = glr
        child = self.rsrc.getChild(b'logout', mock.Mock(name='req'))
        self.assertIdentical(child, glr())


class AuthBase(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    async def setUp(self) -> Any:  # type: ignore[override]
        self.setup_test_reactor()
        self.auth = auth.AuthBase()
        self.master = await self.make_master(url='h:/a/b/')
        self.auth.master = self.master
        self.req = self.make_request(b'/')

    async def test_maybeAutoLogin(self) -> None:
        self.assertEqual(await self.auth.maybeAutoLogin(self.req), None)  # type: ignore[func-returns-value]

    def test_getLoginResource(self) -> None:
        with self.assertRaises(Error):
            self.auth.getLoginResource()

    async def test_updateUserInfo(self) -> None:
        self.auth.userInfoProvider = auth.UserInfoProviderBase()
        self.auth.userInfoProvider.getUserInfo = lambda username: defer.succeed({'info': username})  # type: ignore[method-assign]
        self.req.session.user_info = {'username': 'elvira'}
        await self.auth.updateUserInfo(self.req)
        self.assertEqual(self.req.session.user_info, {'info': 'elvira', 'username': 'elvira'})

    # def getConfigDict(self) -> None:
    #    self.assertEqual(auth.getConfigDict(), {'name': 'AuthBase'})


class UseAuthInfoProviderBase(unittest.TestCase):
    async def test_getUserInfo(self) -> None:
        uip = auth.UserInfoProviderBase()
        self.assertEqual(await uip.getUserInfo('jess'), {'email': 'jess'})


class NoAuth(unittest.TestCase):
    def test_exists(self) -> None:
        assert auth.NoAuth  # type: ignore[truthy-function]


class RemoteUserAuth(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    async def setUp(self) -> Any:  # type: ignore[override]
        self.setup_test_reactor()
        self.auth = auth.RemoteUserAuth(header='HDR')
        await self.make_master()
        self.request = self.make_request(b'/')

    async def test_maybeAutoLogin(self) -> None:
        self.request.input_headers[b'HDR'] = b'rachel@foo.com'
        await self.auth.maybeAutoLogin(self.request)
        self.assertEqual(
            self.request.session.user_info,
            {'username': 'rachel', 'realm': 'foo.com', 'email': 'rachel'},
        )

    async def test_maybeAutoLogin_no_header(self) -> None:
        try:
            await self.auth.maybeAutoLogin(self.request)
        except Error as e:
            self.assertEqual(int(e.status), 403)
        else:
            self.fail("403 expected")

    async def test_maybeAutoLogin_mismatched_value(self) -> None:
        self.request.input_headers[b'HDR'] = b'rachel'
        try:
            await self.auth.maybeAutoLogin(self.request)
        except Error as e:
            self.assertEqual(int(e.status), 403)
        else:
            self.fail("403 expected")

    def test_get_login_resource_does_not_throw(self) -> None:
        self.auth.getLoginResource()


class AuthRealm(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    async def setUp(self) -> Any:  # type: ignore[override]
        self.setup_test_reactor()
        self.auth = auth.NoAuth()
        await self.make_master()

    def test_requestAvatar(self) -> None:
        realm = auth.AuthRealm(self.master, self.auth)
        itfc, rsrc, _ = realm.requestAvatar("me", None, IResource)
        self.assertIdentical(itfc, IResource)
        self.assertIsInstance(rsrc, auth.PreAuthenticatedLoginResource)


class TwistedICredAuthBase(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.setup_test_reactor()

    # twisted.web makes it difficult to simulate the authentication process, so
    # this only tests the mechanics of the getLoginResource method.

    async def test_getLoginResource(self) -> None:
        self.auth = auth.TwistedICredAuthBase(
            credentialFactories=[BasicCredentialFactory("buildbot")],
            checkers=[InMemoryUsernamePasswordDatabaseDontUse(good=b'guy')],
        )
        self.auth.master = await self.make_master(url='h:/a/b/')
        rsrc = self.auth.getLoginResource()
        self.assertIsInstance(rsrc, HTTPAuthSessionWrapper)


class UserPasswordAuth(www.WwwTestMixin, unittest.TestCase):
    def test_passwordStringToBytes(self) -> None:
        login_1: dict[str, str | bytes] = {
            "user_string": "password",
            "user_bytes": b"password",
        }
        correct_login = {b"user_string": b"password", b"user_bytes": b"password"}
        self.auth = auth.UserPasswordAuth(login_1)
        self.assertEqual(self.auth.checkers[0].users, correct_login)

        login_2: list[tuple[str, str | bytes]] = [
            ("user_string", "password"),
            ("user_bytes", b"password"),
        ]
        correct_login = {b"user_string": b"password", b"user_bytes": b"password"}
        self.auth = auth.UserPasswordAuth(login_2)
        self.assertEqual(self.auth.checkers[0].users, correct_login)


class CustomAuth(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    class MockCustomAuth(auth.CustomAuth):
        def check_credentials(self, us: bytes, ps: bytes) -> bool:
            return us == b'fellow' and ps == b'correct'

    def setUp(self) -> None:
        self.setup_test_reactor()

    async def test_callable(self) -> None:
        self.auth = self.MockCustomAuth()
        cred_good = UsernamePassword(b'fellow', b'correct')
        result_good = await self.auth.checkers[0].requestAvatarId(cred_good)
        self.assertEqual(result_good, b'fellow')
        cred_bad = UsernamePassword(b'bandid', b'incorrect')
        with self.assertRaises(UnauthorizedLogin):
            await self.auth.checkers[0].requestAvatarId(cred_bad)


class LoginResource(TestReactorMixin, www.WwwTestMixin, AuthResourceMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpAuthResource()

    async def test_render(self) -> None:
        self.rsrc = auth.LoginResource(self.master)  # type: ignore[arg-type]
        self.rsrc.renderLogin = mock.Mock(  # type: ignore[method-assign]
            spec=self.rsrc.renderLogin, return_value=defer.succeed(b'hi')
        )

        await self.render_resource(self.rsrc, b'/auth/login')
        self.rsrc.renderLogin.assert_called_with(mock.ANY)


class PreAuthenticatedLoginResource(
    TestReactorMixin, www.WwwTestMixin, AuthResourceMixin, unittest.TestCase
):
    async def setUp(self) -> Any:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpAuthResource()
        self.rsrc = auth.PreAuthenticatedLoginResource(self.master, b'him')

    async def test_render(self) -> None:
        self.auth.maybeAutoLogin = mock.Mock()

        def updateUserInfo(request: server.Request) -> None:
            session = request.getSession()
            session.user_info['email'] = session.user_info['username'] + "@org"
            session.updateSession(request)

        self.auth.updateUserInfo = mock.Mock(side_effect=updateUserInfo)

        res = await self.render_resource(self.rsrc, b'/auth/login')
        self.assertEqual(res, {'redirected': b'h:/a/b/#/'})
        self.assertFalse(self.auth.maybeAutoLogin.called)
        self.auth.updateUserInfo.assert_called_with(mock.ANY)
        self.assertEqual(self.master.session.user_info, {'email': 'him@org', 'username': 'him'})  # type: ignore[attr-defined]


class LogoutResource(TestReactorMixin, www.WwwTestMixin, AuthResourceMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpAuthResource()
        self.rsrc = auth.LogoutResource(self.master)  # type: ignore[arg-type]

    async def test_render(self) -> None:
        self.master.session.expire = mock.Mock()  # type: ignore[attr-defined]
        res = await self.render_resource(self.rsrc, b'/auth/logout')
        self.assertEqual(res, {'redirected': b'h:/a/b/#/'})
        self.master.session.expire.assert_called_with()  # type: ignore[attr-defined]

    async def test_render_with_crlf(self) -> None:
        self.master.session.expire = mock.Mock()  # type: ignore[attr-defined]
        res = await self.render_resource(self.rsrc, b'/auth/logout?redirect=%0d%0abla')
        # everything after a %0d shall be stripped
        self.assertEqual(res, {'redirected': b'h:/a/b/#'})
        self.master.session.expire.assert_called_with()  # type: ignore[attr-defined]
