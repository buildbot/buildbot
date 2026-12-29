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

import importlib
import re

from parameterized import parameterized
from twisted.trial import unittest

import buildbot

PLUGIN_MODULES = [
    "buildbot_www",
    "buildbot_console_view",
    "buildbot_grid_view",
    "buildbot_waterfall_view",
    "buildbot_wsgi_dashboards",
    "buildbot_badges",
]


class PluginMasterVersion(unittest.TestCase):
    def reload_plugin(self, module_name: str, master_version: str, plugin_version: str) -> None:
        # a master older than any plugin, whatever versions are installed
        self.patch(buildbot, "version", "0")
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            raise unittest.SkipTest(f"{module_name} is not installed") from None
        # runs once the versions below are unpatched
        self.addCleanup(importlib.reload, module)
        self.patch(buildbot, "version", master_version)
        self.patch(importlib.import_module(f"{module_name}._version"), "version", plugin_version)
        importlib.reload(module)

    @parameterized.expand([
        (f"{module_name}_{case}", module_name, master_version, plugin_version)
        for module_name in PLUGIN_MODULES
        for case, master_version, plugin_version in [
            ("same", "4.4.0", "4.4.0"),
            ("older_master", "4.4.0", "4.4.1"),
            ("older_dev_master", "4.4.1.dev3", "4.4.1"),
            ("same_dev", "4.4.1.dev3", "4.4.1.dev3"),
            ("dev_plugin", "4.4.1", "4.4.1.dev3"),
            ("same_rc", "4.4.0rc1", "4.4.0rc1"),
            ("post_master", "4.4.0.post1", "4.4.0"),
        ]
    ])
    def test_accepts_master(
        self, name: str, module_name: str, master_version: str, plugin_version: str
    ) -> None:
        self.reload_plugin(module_name, master_version, plugin_version)

    @parameterized.expand([
        (f"{module_name}_{case}", module_name, master_version, plugin_version, install_version)
        for module_name in PLUGIN_MODULES
        for case, master_version, plugin_version, install_version in [
            ("newer_master", "4.4.1", "4.4.0", "4.4.1"),
            ("newer_dev_master", "4.4.1.dev3", "4.4.0", "4.4.1"),
            ("newer_rc_master", "4.4.1rc1", "4.4.0", "4.4.1"),
            ("newer_post_master", "4.4.1.post1", "4.4.0", "4.4.1"),
        ]
    ])
    def test_refuses_newer_master(
        self,
        name: str,
        module_name: str,
        master_version: str,
        plugin_version: str,
        install_version: str,
    ) -> None:
        with self.assertRaisesRegex(
            RuntimeError,
            f" {re.escape(plugin_version)} does not support the newer buildbot "
            f"{re.escape(master_version)}: upgrade buildbot-[a-z-]+ to "
            f"{re.escape(install_version)} or newer$",
        ):
            self.reload_plugin(module_name, master_version, plugin_version)
