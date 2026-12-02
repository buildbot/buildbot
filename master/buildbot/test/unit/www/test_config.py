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

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType

import json
import os
from unittest import mock

from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import www
from buildbot.util import bytes2unicode
from buildbot.www import auth
from buildbot.www import config
from buildbot.www.authz.authz import Authz
from buildbot.www.authz.authz import Forbidden


class Utils(unittest.TestCase):
    def test_serialize_www_frontend_theme_to_css(self) -> None:
        self.maxDiff = None
        self.assertEqual(
            config.serialize_www_frontend_theme_to_css({}, indent=4),
            """\
--bb-avatar-bg-color: #ccc;
    --bb-background-color: #fff;
    --bb-border-color: #ddd;
    --bb-btn-background-color: #fff;
    --bb-btn-border-color: #ccc;
    --bb-btn-hover-background-color: #e6e6e6;
    --bb-btn-hover-border-color: #adadad;
    --bb-card-bg-color: #f5f5f5;
    --bb-card-border-color: #ddd;
    --bb-card-header-text-color: #333;
    --bb-dropdown-bg-color: #f7f7f7;
    --bb-dropdown-border-color: #ebebeb;
    --bb-dropdown-hover-bg-color: #f5f5f5;
    --bb-highlight-border-color: #ffff00;
    --bb-home-card-header-bg-color: #337ab7;
    --bb-link-color: #337ab7;
    --bb-muted-text-color: #555;
    --bb-navbar-separator-color: #ccc;
    --bb-panel-separator-bg-color: #ddd;
    --bb-sidebar-background-color: #30426a;
    --bb-sidebar-button-current-background-color: #273759;
    --bb-sidebar-button-current-text-color: #b2bfdc;
    --bb-sidebar-button-hover-background-color: #1b263d;
    --bb-sidebar-button-hover-text-color: #fff;
    --bb-sidebar-button-text-color: #b2bfdc;
    --bb-sidebar-footer-background-color: #273759;
    --bb-sidebar-header-background-color: #273759;
    --bb-sidebar-header-text-color: #fff;
    --bb-sidebar-stripe-current-color: #8c5e10;
    --bb-sidebar-stripe-hover-color: #e99d1a;
    --bb-sidebar-title-text-color: #627cb7;
    --bb-tag-active-bg-color: #5cb85c;
    --bb-tag-bg-color: #777;
    --bb-text-color: #333;""",
        )


class TestConfigResource(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.setup_test_reactor()

    @defer.inlineCallbacks
    def test_render(self) -> InlineCallbacksType[None]:
        _auth = auth.NoAuth()
        _auth.maybeAutoLogin = mock.Mock()  # type: ignore[method-assign]

        custom_versions = [['test compoent', '0.1.2'], ['test component 2', '0.2.1']]

        master = yield self.make_master(url='h:/a/b/', auth=_auth, versions=custom_versions)
        rsrc = config.ConfigResource(master)
        rsrc.reconfigResource(master.config)

        vjson = [list(v) for v in config.get_environment_versions()] + custom_versions

        res = yield self.render_resource(rsrc, b'/config')
        res_json = json.loads(bytes2unicode(res))  # type: ignore[arg-type]
        exp = {
            "authz": {},
            "titleURL": "http://buildbot.net/",
            "versions": vjson,
            "title": "Buildbot",
            "auth": {"name": "NoAuth"},
            "user": {"anonymous": True},
            "buildbotURL": "h:/a/b/",
            "multiMaster": False,
            "port": None,
            "user_any_access_allowed": False,
        }
        self.assertEqual(res_json, exp)

    async def test_render_configured_plugins_frontend_config(self) -> None:
        master = await self.make_master(plugins={'extra': {}})
        apps = {'base': mock.Mock(), 'extra': mock.Mock()}
        apps['base'].get_frontend_config.return_value = {'from_base': 1}
        apps['extra'].get_frontend_config.return_value = {'from_extra': 2}
        master.www.base_plugin_name = 'base'
        master.www.apps = apps
        rsrc = config.ConfigResource(master)  # type: ignore[arg-type]
        rsrc.reconfigResource(master.config)

        res = await self.render_resource(rsrc, b'/config')
        res_json = json.loads(bytes2unicode(res))

        self.assertEqual((res_json['from_base'], res_json['from_extra']), (1, 2))

    @defer.inlineCallbacks
    def test_render_with_default_page(self) -> InlineCallbacksType[None]:
        _auth = auth.NoAuth()
        _auth.maybeAutoLogin = mock.Mock()  # type: ignore[method-assign]

        custom_versions = [['test compoent', '0.1.2'], ['test component 2', '0.2.1']]

        master = yield self.make_master(
            url='h:/a/b/', auth=_auth, versions=custom_versions, default_page='console'
        )
        rsrc = config.ConfigResource(master)
        rsrc.reconfigResource(master.config)

        vjson = [list(v) for v in config.get_environment_versions()] + custom_versions

        res = yield self.render_resource(rsrc, b'/config')
        res_json = json.loads(bytes2unicode(res))  # type: ignore[arg-type]
        exp = {
            "authz": {},
            "titleURL": "http://buildbot.net/",
            "versions": vjson,
            "title": "Buildbot",
            "auth": {"name": "NoAuth"},
            "user": {"anonymous": True},
            "buildbotURL": "h:/a/b/",
            "multiMaster": False,
            "port": None,
            "default_page": "console",
            "user_any_access_allowed": False,
        }
        self.assertEqual(res_json, exp)

    async def test_render_base_plugin_frontend_config(self) -> None:
        master = await self.make_master(custom_themes_dir='/srv/themes')
        themes = [{'name': 'green', 'color_scheme': 'dark'}]
        master.www.apps.get.return_value.get_frontend_config.return_value = {'themes': themes}
        rsrc = config.ConfigResource(master)  # type: ignore[arg-type]
        rsrc.reconfigResource(master.config)

        res = await self.render_resource(rsrc, b'/config')
        res_json = json.loads(bytes2unicode(res))

        self.assertNotIn('custom_themes_dir', res_json)
        self.assertEqual(res_json['themes'], themes)


class IndexResourceTest(TestReactorMixin, www.WwwTestMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.setup_test_reactor()

    def get_react_base_path(self) -> str:
        path = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
        for _ in range(0, 4):
            path = os.path.dirname(path)
        return os.path.join(path, 'www/base')

    def find_matching_line(self, lines: list[str], match: str, start_i: int) -> int | None:
        for i in range(start_i, len(lines)):
            if match in lines[i]:
                return i
        return None

    def extract_config_json(self, res: str) -> Any:
        lines = res.split('\n')

        first_line = self.find_matching_line(lines, '<script id="bb-config">', 0)
        if first_line is None:
            raise RuntimeError("Could not find first config line")
        first_line += 1

        last_line = self.find_matching_line(lines, '</script>', first_line)
        if last_line is None:
            raise RuntimeError("Could not find last config line")

        config_json = '\n'.join(lines[first_line:last_line])
        config_json = config_json.replace('window.buildbotFrontendConfig = ', '').strip()
        config_json = config_json.strip(';').strip()
        return json.loads(config_json)

    @parameterized.expand([
        ('anonymous_user_cant_read', False, None, {'anonymous': True}),
        ('anonymous_user', True, None, {'anonymous': True}),
        (
            'logged_in_user',
            True,
            {"name": 'me', "email": 'me@me.org'},
            {"email": "me@me.org", "name": "me"},
        ),
    ])
    @defer.inlineCallbacks
    def test_render(
        self,
        name: str,
        allowed_read_something: bool,
        user_info: dict[str, str] | None,
        expected_user: dict[str, Any],
    ) -> InlineCallbacksType[None]:
        _auth = auth.NoAuth()
        _auth.maybeAutoLogin = mock.Mock()  # type: ignore[method-assign]

        custom_versions = [['test compoent', '0.1.2'], ['test component 2', '0.2.1']]

        master = yield self.make_master(
            url='h:/a/b/', auth=_auth, versions=custom_versions, plugins={}
        )
        if user_info is not None:
            master.session.user_info = user_info

        # See https://github.com/python/cpython/issues/100739 why unsafe=True is needed
        master.www.authz = mock.Mock(spec=Authz, unsafe=True)
        if not allowed_read_something:
            master.www.authz.assertUserAllowed = mock.Mock(side_effect=Forbidden(b'forbidden'))

        # IndexResource only uses static path to get index.html. In the source checkout
        # index.html resides not in www/base/public but in www/base. Thus
        # base path is sent to IndexResource.
        rsrc = config.IndexResource(master, self.get_react_base_path())
        rsrc.reconfigResource(master.config)

        vjson = [list(v) for v in config.get_environment_versions()] + custom_versions

        res = yield self.render_resource(rsrc, b'/')
        config_json = self.extract_config_json(bytes2unicode(res))  # type: ignore[arg-type]

        _auth.maybeAutoLogin.assert_called_with(mock.ANY)
        exp = {
            "authz": {},
            "titleURL": "http://buildbot.net/",
            "versions": vjson,
            "title": "Buildbot",
            "auth": {"name": "NoAuth"},
            "user": expected_user,
            "user_any_access_allowed": allowed_read_something,
            "buildbotURL": "h:/a/b/",
            "multiMaster": False,
            "port": None,
            "plugins": {},
        }
        self.assertEqual(config_json, exp)

    async def test_render_remote_user_auto_login(self) -> None:
        master = await self.make_master(url='h:/a/b/', auth=auth.RemoteUserAuth(), plugins={})

        def assertUserAllowed(
            ep: Any, action: Any, options: Any, user_info: dict[str, Any]
        ) -> None:
            if user_info.get('anonymous'):
                raise Forbidden(b'forbidden')

        master.www.authz = mock.Mock(spec=Authz, unsafe=True)
        master.www.authz.assertUserAllowed = mock.Mock(side_effect=assertUserAllowed)

        rsrc = config.IndexResource(master, self.get_react_base_path())  # type: ignore[arg-type]
        rsrc.reconfigResource(master.config)

        res = await self.render_resource(rsrc, b'/', extraHeaders={b'REMOTE_USER': b'alice@realm'})
        config_json = self.extract_config_json(bytes2unicode(res))

        self.assertEqual(
            config_json['user'],
            {'username': 'alice', 'realm': 'realm', 'email': 'alice'},
        )
        self.assertTrue(config_json['user_any_access_allowed'])
        self.assertNotIn('on_load_warning', config_json)

    @defer.inlineCallbacks
    def test_render_non_ascii_index(self) -> InlineCallbacksType[None]:
        # index.html must be read and served as UTF-8 regardless of the system
        # locale, which may be ASCII when LC_ALL/LANG are not set (issue #5502)
        static_dir = self.mktemp()
        os.mkdir(static_dir)
        with open(os.path.join(static_dir, 'index.html'), 'w', encoding='utf-8') as f:
            f.write(
                '<!DOCTYPE html>\n'
                '<html lang="en">\n'
                '<head><meta charset="utf-8"><title>Büildböt ✓</title></head>\n'
                '<body> <!-- BUILDBOT_CONFIG_PLACEHOLDER --></body>\n'
                '</html>\n'
            )

        master = yield self.make_master(url='h:/a/b/', plugins={})
        master.www.authz = mock.Mock(spec=Authz, unsafe=True)

        rsrc = config.IndexResource(master, static_dir)
        rsrc.reconfigResource(master.config)

        res = yield self.render_resource(rsrc, b'/')
        page = res.decode('utf-8')
        self.assertIn('Büildböt ✓', page)
        self.assertIn('window.buildbotFrontendConfig', page)
