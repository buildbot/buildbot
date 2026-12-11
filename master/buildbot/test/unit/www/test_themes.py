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
from unittest import mock

from parameterized import parameterized
from twisted.trial import unittest

from buildbot.config.errors import capture_config_errors
from buildbot.config.master import MasterConfig
from buildbot.plugins.db import get_plugins
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.test.util.www import FakeRequest
from buildbot.test.util.www import RequiresWwwMixin

LIGHT_CSS = ':root {\n  color-scheme: light;\n  --bb-a: #fff;\n  --bb-b: #000;\n}\n'
DARK_CSS = ':root {\n  color-scheme: dark;\n  --bb-a: #000;\n  --bb-b: #fff;\n}\n'


class BaseApplicationThemes(RequiresWwwMixin, ConfigErrorsMixin, unittest.TestCase):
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
        self.custom_dir = Path(self.mktemp()).absolute()
        self.custom_dir.mkdir()

    def write_files(self, dirname: Path, files: dict[str, str | bytes]) -> None:
        dirname.mkdir(parents=True, exist_ok=True)
        for filename, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            (dirname / filename).write_bytes(data)

    def check(self, custom_themes_dir: Any, basedir: Path = Path('/unused')) -> None:
        self.app.check_config({'custom_themes_dir': custom_themes_dir}, basedir)

    def reconfig(self, custom_themes_dir: Any, basedir: Path = Path('/unused')) -> None:
        self.app.reconfig({'custom_themes_dir': custom_themes_dir}, basedir)

    def test_no_custom_themes_dir(self) -> None:
        with capture_config_errors() as errors:
            self.app.check_config({}, Path('/unused'))

        self.assertEqual(errors.errors, [])

    @parameterized.expand([
        ('light_no_custom_themes_dir', 'light', False),
        ('light_custom_themes_dir', 'light', True),
        ('dark_no_custom_themes_dir', 'dark', False),
        ('dark_custom_themes_dir', 'dark', True),
    ])
    def test_builtin_missing(self, _name: str, builtin: str, with_custom_dir: bool) -> None:
        Path(self.app.static_dir, 'themes', f'{builtin}.css').unlink()
        www_cfg = {'custom_themes_dir': self.custom_dir} if with_custom_dir else {}

        with capture_config_errors() as errors:
            self.app.check_config(www_cfg, Path('/unused'))

        self.assertConfigError(errors, f"the built-in {builtin} theme is missing")

    def test_builtins_only(self) -> None:
        self.app.reconfig({}, Path('/unused'))

        self.assertEqual(
            {name: theme.color_scheme for name, theme in self.app.themes.items()},
            {'light': 'light', 'dark': 'dark'},
        )

    def test_custom_theme_added(self) -> None:
        css = '/* --bb-comment: 1; */\n:root { color-scheme: dark; --bb-a: red; --bb-b: blue }\n'
        self.write_files(
            self.custom_dir,
            # macOS AppleDouble files hold binary metadata
            {'green.css': css, 'README.txt': 'ignored', '._green.css': b'\x00\x05\x16\x07'},
        )

        with capture_config_errors() as errors:
            self.check(self.custom_dir)
        self.reconfig(self.custom_dir)

        self.assertEqual(errors.errors, [])
        self.assertEqual(sorted(self.app.themes), ['dark', 'green', 'light'])
        self.assertEqual(self.app.themes['green'].css, css.encode())
        self.assertEqual(self.app.themes['green'].color_scheme, 'dark')

    def test_custom_theme_overrides_builtin(self) -> None:
        css = ':root { color-scheme: light; --bb-a: red; }\n'
        self.write_files(self.custom_dir, {'light.css': css})

        self.reconfig(self.custom_dir)

        themes_resource = self.app.resource.children[b'themes']
        self.assertEqual(themes_resource.children[b'light.css'].data, css.encode())
        # the frontend loads the one of the same color-scheme under a theme,
        # for the variables the theme does not declare
        builtin_resource = themes_resource.children[b'builtin']
        self.assertEqual(builtin_resource.children[b'light.css'].data, LIGHT_CSS.encode())
        self.assertEqual(builtin_resource.children[b'dark.css'].data, DARK_CSS.encode())

    @parameterized.expand([
        (
            'missing_color_scheme',
            'green.css',
            ':root { --bb-a: red; --bb-b: blue; }',
            "must declare 'color-scheme: light' or 'color-scheme: dark'",
        ),
        (
            'invalid_color_scheme',
            'green.css',
            ':root { color-scheme: blue; --bb-a: red; --bb-b: blue; }',
            "must declare 'color-scheme: light' or 'color-scheme: dark'",
        ),
        (
            'invalid_name',
            'my theme.css',
            ':root { color-scheme: light; --bb-a: red; --bb-b: blue; }',
            "the name may only contain letters, digits, '-' and '_'",
        ),
        (
            'not_utf8',
            'green.css',
            b':root { color-scheme: light; --bb-a: "\xff"; --bb-b: blue; }',
            'is not valid UTF-8',
        ),
    ])
    def test_invalid_custom_theme(
        self, _name: str, filename: str, content: str | bytes, expected_error: str
    ) -> None:
        self.write_files(self.custom_dir, {filename: content})

        with capture_config_errors() as errors:
            self.check(self.custom_dir)

        self.assertConfigError(errors, expected_error)

    @parameterized.expand([
        ('builtin', {'Dark.css': ':root { color-scheme: dark; }'}, 'Dark, dark'),
        (
            'custom',
            {
                'green.css': ':root { color-scheme: light; }',
                'GREEN.css': ':root { color-scheme: light; }',
            },
            'GREEN, green',
        ),
    ])
    def test_theme_names_differing_only_by_case(
        self, _name: str, files: dict[str, str | bytes], names: str
    ) -> None:
        self.write_files(self.custom_dir, files)
        if len(list(self.custom_dir.iterdir())) < len(files):
            raise unittest.SkipTest('case-insensitive filesystem')

        with capture_config_errors() as errors:
            self.check(self.custom_dir)

        self.assertConfigError(errors, f'theme names {names} in')

    def test_theme_file_is_a_directory(self) -> None:
        (self.custom_dir / 'green.css').mkdir()

        with capture_config_errors() as errors:
            self.check(self.custom_dir)

        self.assertConfigError(errors, 'cannot read theme file')

    def test_theme_file_unreadable(self) -> None:
        self.write_files(self.custom_dir, {'green.css': ':root { color-scheme: light; }'})

        self.app.builtin_themes  # noqa: B018  # read before patching
        with (
            mock.patch.object(Path, 'read_bytes', side_effect=PermissionError('denied')),
            capture_config_errors() as errors,
        ):
            self.check(self.custom_dir)

        self.assertConfigError(errors, 'cannot read theme file')

    def test_themes_dir_unlistable(self) -> None:
        self.app.builtin_themes  # noqa: B018  # read before patching
        with (
            mock.patch.object(Path, 'iterdir', side_effect=PermissionError('denied')),
            capture_config_errors() as errors,
        ):
            self.check(self.custom_dir)

        self.assertConfigError(errors, 'cannot list theme directory')

    def test_missing_custom_themes_dir(self) -> None:
        missing_dir = self.custom_dir / 'nope'

        with capture_config_errors() as errors:
            self.check(missing_dir)

        self.assertConfigError(errors, f"custom_themes_dir'] '{missing_dir}' is not a directory")

    def test_invalid_custom_themes_dir_type(self) -> None:
        with capture_config_errors() as errors:
            self.check(42)

        self.assertConfigError(errors, "should be a str or pathlib.Path")

    @parameterized.expand([
        ('str', 'green'),
        ('path', Path('green')),
    ])
    def test_relative_dir_resolved_from_basedir(self, _name: str, value: Any) -> None:
        self.write_files(self.custom_dir / 'green', {'green.css': DARK_CSS})

        with capture_config_errors() as errors:
            self.check(value, basedir=self.custom_dir)
        self.reconfig(value, basedir=self.custom_dir)

        self.assertEqual(errors.errors, [])
        self.assertIn('green', self.app.themes)

    def test_reconfig(self) -> None:
        css = ':root { color-scheme: dark; --bb-a: red; --bb-b: blue; }\n'
        self.write_files(self.custom_dir, {'green.css': css})

        self.reconfig(self.custom_dir)

        themes_resource = self.app.resource.children[b'themes']
        self.assertEqual(
            sorted(themes_resource.children),
            [b'builtin', b'dark.css', b'green.css', b'light.css'],
        )
        self.assertEqual(themes_resource.children[b'green.css'].data, css.encode())

    def render_theme(self, if_none_match: bytes | None) -> FakeRequest:
        self.reconfig(None)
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
        self.write_files(self.custom_dir, {'green.css': DARK_CSS})
        self.reconfig(self.custom_dir)

        self.assertEqual(
            self.app.get_frontend_config(),
            {
                'themes': [
                    {'name': 'dark', 'color_scheme': 'dark'},
                    {'name': 'green', 'color_scheme': 'dark'},
                    {'name': 'light', 'color_scheme': 'light'},
                ]
            },
        )


class LoadWwwBasePlugin(RequiresWwwMixin, unittest.TestCase):
    @parameterized.expand([
        ('absolute', lambda basedir: basedir / 'master.cfg', lambda basedir: basedir),
        ('relative', lambda basedir: 'master.cfg', lambda basedir: Path.cwd()),
    ])
    def test_checks_base_plugin_config(
        self, _name: str, make_filename: Any, expected_basedir: Any
    ) -> None:
        basedir = Path(self.mktemp()).absolute()
        www_cfg = {'custom_themes_dir': 'themes'}
        cfg = MasterConfig()

        base_app = get_plugins('www', None).get('base')
        with mock.patch.object(base_app, 'check_config') as check_config:
            cfg.load_www(str(make_filename(basedir)), {'www': www_cfg})

        self.assertEqual(cfg.www_basedir, expected_basedir(basedir))
        check_config.assert_called_once_with(cfg.www, cfg.www_basedir)
