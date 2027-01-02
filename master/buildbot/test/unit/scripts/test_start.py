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
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from twisted.internet.utils import getProcessOutputAndValue
from twisted.trial import unittest

from buildbot.scripts import start
from buildbot.test.util import dirs
from buildbot.test.util import misc
from buildbot.test.util.decorators import skipUnlessPlatformIs
from buildbot.util import asyncSleep

if TYPE_CHECKING:
    from twisted.internet import defer


def mkconfig(**kwargs: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        'quiet': False,
        'basedir': os.path.abspath('basedir'),
        'nodaemon': False,
    }
    config.update(kwargs)
    return config


fake_master_tac = """\
from twisted.application import service
from twisted.internet import reactor
from twisted.python import log
application = service.Application('highscore')
class App(service.Service):
    def startService(self):
        super().startService()
        log.msg("BuildMaster is running") # heh heh heh
        reactor.callLater(0, reactor.stop)
app = App()
app.setServiceParent(application)
# isBuildmasterDir wants to see this -> Application('buildmaster')
"""


class TestStart(misc.StdoutAssertionsMixin, dirs.DirsMixin, unittest.TestCase):
    def setUp(self) -> None:
        # On slower machines with high CPU oversubscription this test may take longer to run than
        # the default timeout.
        self.timeout = 20

        self.setUpDirs('basedir')
        with open(os.path.join('basedir', 'buildbot.tac'), "w", encoding='utf-8') as f:
            f.write(fake_master_tac)
        self.setUpStdoutAssertions()

    # tests

    def test_start_not_basedir(self) -> None:
        self.assertEqual(start.start(mkconfig(basedir='doesntexist')), 1)
        self.assertInStdout('invalid buildmaster directory')

    async def remove_basedir_after_shutdown(self) -> None:
        # twistd logs this last, once it no longer creates or removes files in basedir
        log_path = Path('basedir', 'twistd.log')
        while not (
            log_path.exists() and 'Server Shut Down.' in log_path.read_text(encoding='utf-8')
        ):
            await asyncSleep(0.01)

        # Windows refuses to delete the working directory of a process that is still exiting
        while True:
            try:
                shutil.rmtree('basedir')
                return
            except PermissionError:
                await asyncSleep(0.01)

    def runStart(self, **config: Any) -> defer.Deferred[tuple[bytes, bytes, int]]:
        args = [
            '-c',
            'from buildbot.scripts.start import start; import sys; '
            f'sys.exit(start({mkconfig(**config)!r}))',
        ]
        # start() may return before the daemon is done.
        # Left running, it would write to the 'basedir' of the tests that run next.
        self.addCleanup(self.remove_basedir_after_shutdown)
        env = os.environ.copy()
        env['PYTHONPATH'] = os.pathsep.join(sys.path)
        return getProcessOutputAndValue(sys.executable, args=args, env=env)

    def assert_stderr_ok(self, err: bytes) -> None:
        lines = err.split(b'\n')
        good_warning_parts = [b'32-bit Python on a 64-bit', b'cryptography.hazmat.bindings']
        for line in lines:
            is_line_good = False
            if line == b'':
                is_line_good = True
            else:
                for part in good_warning_parts:
                    if part in line:
                        is_line_good = True
                        break
            if not is_line_good:
                self.assertEqual(err, b'')  # not valid warning

    async def test_start_no_daemon(self) -> None:
        (_, err, rc) = await self.runStart(nodaemon=True)
        self.assert_stderr_ok(err)
        self.assertEqual(rc, 0)

    async def test_start_quiet(self) -> None:
        res = await self.runStart(quiet=True)

        self.assertEqual(res[0], b'')
        self.assert_stderr_ok(res[1])
        self.assertEqual(res[2], 0)

    @skipUnlessPlatformIs('posix')
    async def test_start_timeout_nonnumber(self) -> None:
        (out, err, rc) = await self.runStart(start_timeout='a')

        self.assertEqual((rc, err), (1, b''))
        self.assertSubstring(b'Start timeout must be a number\n', out)

    @skipUnlessPlatformIs('posix')
    async def test_start_timeout_number_string(self) -> None:
        # integer values from command-line options come in as strings
        res = await self.runStart(start_timeout='10')

        self.assertEqual(res, (mock.ANY, b'', 0))

    @skipUnlessPlatformIs('posix')
    async def test_start(self) -> None:
        (out, err, rc) = await self.runStart()

        self.assertEqual((rc, err), (0, b''))
        self.assertSubstring(b'buildmaster appears to have (re)started correctly', out)

    # the remainder of this script does obscene things:
    #  - forks
    #  - shells out to tail
    #  - starts and stops the reactor
    # so testing it will be *far* more pain than is worthwhile
