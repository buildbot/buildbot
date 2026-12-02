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

from pathlib import Path
from typing import Any

from parameterized import parameterized
from twisted.trial import unittest

from buildbot.test.util.www import FakeRequest
from buildbot.test.util.www import RequiresWwwMixin

LIGHT_CSS = ':root {\n  color-scheme: light;\n  --bb-a: #fff;\n  --bb-b: #000;\n}\n'
DARK_CSS = ':root {\n  color-scheme: dark;\n  --bb-a: #000;\n  --bb-b: #fff;\n}\n'


class BaseApplicationThemes(RequiresWwwMixin, unittest.TestCase):
    def setUp(self) -> None:
        from buildbot_www import BaseApplication  # type: ignore[import-not-found,unused-ignore,import-untyped]  # noqa: PLC0415

        self.app = BaseApplication('buildbot_www', 'test')
        self.app.static_dir = self.mktemp()
        self.write_files(
            Path(self.app.static_dir, 'themes'),
            {
                'light.css': LIGHT_CSS,
                'dark.css': DARK_CSS,
            },
        )

    def write_files(self, dirname: Path, files: dict[str, str | bytes]) -> None:
        dirname.mkdir(parents=True, exist_ok=True)
        for filename, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            (dirname / filename).write_bytes(data)

    def test_builtins_only(self) -> None:
        self.app.reconfig({}, Path('/unused'))

        self.assertEqual(
            {name: theme.color_scheme for name, theme in self.app.themes.items()},
            {'light': 'light', 'dark': 'dark'},
        )

    def test_reconfig(self) -> None:
        self.app.reconfig({}, Path('/unused'))

        themes_resource = self.app.resource.children[b'themes']
        self.assertEqual(sorted(themes_resource.children), [b'dark.css', b'light.css'])
        self.assertEqual(themes_resource.children[b'dark.css'].data, DARK_CSS.encode())

    def render_theme(self, if_none_match: bytes | None) -> FakeRequest:
        self.app.reconfig({}, Path('/unused'))
        request = FakeRequest(b'/themes/dark.css')
        if if_none_match is not None:
            request.input_headers[b'if-none-match'] = if_none_match
        request.written = (
            self.app.resource.children[b'themes'].children[b'dark.css'].render(request)
        )
        return request

    def test_theme_served_with_etag(self) -> None:
        request = self.render_theme(None)

        self.assertEqual(request.responseCode, 200)
        self.assertEqual(request.written, DARK_CSS.encode())
        self.assertEqual(request.headers[b'Cache-Control'], [b'public,max-age=0'])
        self.assertEqual(len(request.headers[b'ETag']), 1)

    @parameterized.expand([
        ('single', lambda etag: etag),
        ('in_list', lambda etag: b'"other", ' + etag),
    ])
    def test_theme_not_modified(self, _name: str, if_none_match: Any) -> None:
        etag = self.render_theme(None).headers[b'ETag'][0]

        request = self.render_theme(if_none_match(etag))

        self.assertEqual(request.responseCode, 304)
        self.assertEqual(request.written, b'')

    def test_theme_modified(self) -> None:
        request = self.render_theme(b'"stale"')

        self.assertEqual(request.responseCode, 200)
        self.assertEqual(request.written, DARK_CSS.encode())

    def test_get_frontend_config(self) -> None:
        self.app.reconfig({}, Path('/unused'))

        self.assertEqual(
            self.app.get_frontend_config(),
            {
                'themes': [
                    {'name': 'dark', 'color_scheme': 'dark'},
                    {'name': 'light', 'color_scheme': 'light'},
                ]
            },
        )
