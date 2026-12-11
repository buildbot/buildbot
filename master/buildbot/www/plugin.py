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

import importlib.metadata
import importlib.resources
from typing import TYPE_CHECKING
from typing import Any

from twisted.web import static

from buildbot.util import bytes2unicode

if TYPE_CHECKING:
    from pathlib import Path


class Application:
    def __init__(self, package_name: str, description: str, ui: bool = True) -> None:
        self.description = description

        version_file = importlib.resources.files(package_name).joinpath("VERSION")
        if version_file.is_file():
            self.version = bytes2unicode(version_file.read_bytes())
        else:
            self.version = importlib.metadata.version(package_name)

        self.static_dir = str(importlib.resources.files(package_name) / "static")
        self.resource = static.File(self.static_dir)
        self.ui = ui

    def setMaster(self, master: object) -> None:
        self.master = master

    def setConfiguration(self, config: object) -> None:
        self.config = config

    def check_config(self, www_cfg: dict[str, Any], basedir: Path) -> None:
        """Validates c['www'] at config load, reporting with config.error."""

    def reconfig(self, www_cfg: dict[str, Any], basedir: Path) -> None:
        """Applies c['www'] at startup and on reconfig, with the arguments check_config got."""

    def get_frontend_config(self) -> dict[str, Any]:
        """Entries added to the config served by '/config'."""
        return {}

    def __repr__(self) -> str:
        return (
            "www.plugin.Application(version={version}, "
            "description={description}, "
            "static_dir={static_dir})"
        ).format(**self.__dict__)
