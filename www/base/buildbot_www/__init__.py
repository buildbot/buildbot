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

import hashlib
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

from packaging.version import Version
from twisted.web import http
from twisted.web import resource
from twisted.web import static
from typing_extensions import override

import buildbot
from buildbot.config.errors import error
from buildbot.www.plugin import Application
from buildbot_www._version import version

_master_version = Version(buildbot.version)
_plugin_version = Version(version)
# a master newer than the plugin may have changed the APIs the plugin uses
if Version(_master_version.base_version) > Version(_plugin_version.base_version):
    raise RuntimeError(
        f"buildbot-www {version} does not support the newer buildbot {buildbot.version}: "
        f"upgrade buildbot-www to {_master_version.base_version} or newer"
    )


@dataclass(frozen=True)
class Theme:
    name: str
    css: bytes
    color_scheme: str


_THEME_NAME_RE = re.compile(r'[A-Za-z0-9_-]+')
_CSS_COMMENT_RE = re.compile(r'/\*.*?\*/', re.DOTALL)
_CSS_COLOR_SCHEME_RE = re.compile(r'(?<![\w-])color-scheme\s*:\s*(light|dark)\s*[;}]')


def _read_theme(path: Path) -> Theme | None:
    if not _THEME_NAME_RE.fullmatch(path.stem):
        error(f"theme file {path}: the name may only contain letters, digits, '-' and '_'")
        return None

    try:
        css = path.read_bytes()
    except OSError as e:
        error(f"cannot read theme file {path}: {e}")
        return None
    try:
        # remove css comments
        text = _CSS_COMMENT_RE.sub('', css.decode('utf-8'))
    except UnicodeDecodeError:
        error(f"theme file {path} is not valid UTF-8")
        return None

    color_scheme = _CSS_COLOR_SCHEME_RE.search(text)
    if color_scheme is None:
        error(f"theme file {path} must declare 'color-scheme: light' or 'color-scheme: dark'")
        return None
    return Theme(path.stem, css, color_scheme.group(1))


class _CssResource(static.Data):
    def __init__(self, css: bytes) -> None:
        super().__init__(css, 'text/css; charset=utf-8')
        self.etag = f'"{hashlib.sha256(css).hexdigest()}"'.encode()

    @override
    def render_GET(self, request: Any) -> bytes:
        # revalidated on each load, as a reconfig may change the theme
        request.setHeader(b'Cache-Control', b'public,max-age=0')
        request.setHeader(b'ETag', self.etag)
        if_none_match = request.getHeader(b'if-none-match') or b''
        if self.etag in if_none_match.replace(b',', b' ').split():
            request.setResponseCode(http.NOT_MODIFIED)
            return b''
        return super().render_GET(request)

    render_HEAD = render_GET


def _read_themes_dir(dirname: Path) -> dict[str, Theme]:
    try:
        # iterdir, unlike glob, raises when the directory cannot be listed
        filepaths = sorted(
            path
            for path in dirname.iterdir()
            if path.suffix == '.css' and not path.name.startswith('.')
        )
    except OSError as e:
        error(f"cannot list theme directory {dirname}: {e}")
        return {}
    loaded = {filepath.stem: _read_theme(filepath) for filepath in filepaths}
    return {name: theme for name, theme in loaded.items() if theme is not None}


class BaseApplication(Application):
    def __init__(self, package_name: str, description: str) -> None:
        super().__init__(package_name, description)
        self.themes: dict[str, Theme] = {}

    @cached_property
    def builtin_themes(self) -> dict[str, Theme]:
        builtin_dir = Path(self.static_dir, 'themes')
        return _read_themes_dir(builtin_dir) if builtin_dir.is_dir() else {}

    @override
    def check_config(self, www_cfg: dict[str, Any], basedir: Path) -> None:
        # read here so that broken built-in themes are reported at config load, not on reconfig
        missing = [name for name in ('light', 'dark') if name not in self.builtin_themes]
        for name in missing:
            error(f"the built-in {name} theme is missing from {self.static_dir}")
        if missing:
            return
        self._custom_themes(www_cfg, basedir)

    def _custom_themes(self, www_cfg: dict[str, Any], basedir: Path) -> dict[str, Theme]:
        custom_themes_dir = www_cfg.get('custom_themes_dir')
        if custom_themes_dir is None:
            return {}
        if not isinstance(custom_themes_dir, (str, Path)):
            error("c['www']['custom_themes_dir'] should be a str or pathlib.Path")
            return {}
        # resolved here because check_config does not run from the master basedir
        dirname = basedir / custom_themes_dir
        if not dirname.is_dir():
            error(f"c['www']['custom_themes_dir'] '{dirname}' is not a directory")
            return {}

        custom = _read_themes_dir(dirname)
        # the frontend matches theme names ignoring case
        names_by_folded: dict[str, set[str]] = {}
        for name in {*self.builtin_themes, *custom}:
            names_by_folded.setdefault(name.casefold(), set()).add(name)
        for names in names_by_folded.values():
            if len(names) > 1:
                error(f"theme names {', '.join(sorted(names))} in {dirname} differ only by case")
        return custom

    @override
    def reconfig(self, www_cfg: dict[str, Any], basedir: Path) -> None:
        self.themes = {**self.builtin_themes, **self._custom_themes(www_cfg, basedir)}
        themes_resource = resource.Resource()
        for theme in self.themes.values():
            themes_resource.putChild(f'{theme.name}.css'.encode(), _CssResource(theme.css))
        # the one matching the selected theme's color-scheme is loaded under it,
        # even when a custom theme replaces it
        builtin_resource = resource.Resource()
        for theme in self.builtin_themes.values():
            builtin_resource.putChild(f'{theme.name}.css'.encode(), _CssResource(theme.css))
        themes_resource.putChild(b'builtin', builtin_resource)
        self.resource.putChild(b'themes', themes_resource)

    @override
    def get_frontend_config(self) -> dict[str, Any]:
        return {
            'themes': [
                {'name': theme.name, 'color_scheme': theme.color_scheme}
                for theme in sorted(self.themes.values(), key=lambda theme: theme.name)
            ]
        }


# create the interface for the setuptools entry point
ep = BaseApplication(__package__, "Buildbot UI (React)")

__version__ = version
