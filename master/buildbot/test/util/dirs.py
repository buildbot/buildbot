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

import os
import shutil

from twisted.trial import unittest


class DirsMixin:
    def setUpDirs(self, *dirs: str) -> None:
        """Make sure C{dirs} exist and are empty, and set them up to be deleted
        in tearDown."""
        abs_dirs = [os.path.abspath(dir) for dir in dirs]
        for dir in abs_dirs:
            if os.path.exists(dir):
                shutil.rmtree(dir)
            os.makedirs(dir)

        def cleanup() -> None:
            for dir in abs_dirs:
                if os.path.exists(dir):
                    shutil.rmtree(dir)

        assert isinstance(self, unittest.SynchronousTestCase)
        self.addCleanup(cleanup)
