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
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from packaging.version import Version
from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

import buildbot
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.worker import local

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class TestLocalWorker(ConfigErrorsMixin, TestReactorMixin, unittest.TestCase):
    try:
        from buildbot_worker.bot import LocalWorker as _  # noqa: PLC0415
    except ImportError:
        skip = "buildbot-worker package is not installed"

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        import buildbot_worker  # noqa: PLC0415

        # installed master and worker versions may differ in a dev environment
        self.patch(buildbot_worker, "version", buildbot.version)
        self.master = yield fakemaster.make_master(self, wantDb=True, wantData=True)
        self.botmaster = self.master.botmaster
        self.workers = self.master.workers

    def createWorker(
        self, name: str = 'bot', attached: bool = False, configured: bool = True, **kwargs: Any
    ) -> local.LocalWorker:
        worker = local.LocalWorker(name, **kwargs)
        if configured:
            worker.setServiceParent(self.workers)
        return worker

    @defer.inlineCallbacks
    def test_reconfigService_attrs(self) -> InlineCallbacksType[None]:
        old = self.createWorker(
            'bot',
            max_builds=2,
            notify_on_missing=['me@me.com'],
            missing_timeout=120,
            properties={'a': 'b'},
        )
        new = self.createWorker(
            'bot',
            configured=False,
            max_builds=3,
            notify_on_missing=['her@me.com'],
            missing_timeout=121,
            workdir=os.path.abspath('custom'),
            properties={'a': 'c'},
        )

        old.updateWorker = mock.Mock(side_effect=lambda: defer.succeed(None))  # type: ignore[method-assign]
        yield old.startService()
        self.assertEqual(old.remote_worker.bot.basedir, os.path.abspath('basedir/workers/bot'))

        yield old.reconfigServiceWithSibling(new)

        self.assertEqual(old.max_builds, 3)
        self.assertEqual(old.notify_on_missing, ['her@me.com'])
        self.assertEqual(old.missing_timeout, 121)
        self.assertEqual(old.properties.getProperty('a'), 'c')
        self.assertEqual(old.registration.updates, ['bot'])  # type: ignore[union-attr]
        self.assertTrue(old.updateWorker.called)
        # make sure that we can provide an absolute path
        self.assertEqual(old.remote_worker.bot.basedir, os.path.abspath('custom'))
        yield old.stopService()

    @defer.inlineCallbacks
    def test_workerinfo(self) -> InlineCallbacksType[None]:
        wrk = self.createWorker(
            'bot',
            max_builds=2,
            notify_on_missing=['me@me.com'],
            missing_timeout=120,
            properties={'a': 'b'},
        )
        yield wrk.startService()
        info = yield wrk.conn.remoteGetWorkerInfo()  # type: ignore[union-attr]
        self.assertIn("worker_commands", info)
        yield wrk.stopService()

    @parameterized.expand([
        ("same_release", "4.4.0", "4.4.0"),
        ("rc_master", "4.4.1rc1", "4.4.1"),
        ("post_master", "4.4.0.post1", "4.4.0"),
        ("same_dev", "4.4.1.dev3", "4.4.1.dev3"),
    ])
    def test_worker_version_accepted(
        self, name: str, master_version: str, worker_version: str
    ) -> None:
        import buildbot_worker  # noqa: PLC0415

        self.patch(buildbot, "version", master_version)
        self.patch(buildbot_worker, "version", worker_version)
        self.createWorker('bot', configured=False)

    @parameterized.expand([
        ("older_minor_worker", "4.5.0", "4.4.0", "4.5.0"),
        ("newer_minor_worker", "4.4.0", "4.5.0", "4.4.0"),
        ("newer_major_worker", "4.4.0", "5.4.0", "4.4.0"),
        ("older_patch_worker", "4.4.1", "4.4.0", "4.4.1"),
        ("rc_master", "4.5.0rc1", "4.4.0", "4.5.0"),
        ("post_master", "4.5.0.post1", "4.4.0", "4.5.0"),
        ("dev_master", "4.4.1.dev5", "4.4.0", "4.4.1"),
    ])
    def test_worker_version_mismatch(
        self, name: str, master_version: str, worker_version: str, install_version: str
    ) -> None:
        import buildbot_worker  # noqa: PLC0415

        master_base_version = Version(master_version).base_version

        self.patch(buildbot, "version", master_version)
        self.patch(buildbot_worker, "version", worker_version)
        with self.assertRaisesConfigError(
            f"LocalWorker needs buildbot-worker {master_base_version} to match the master "
            f"{master_version}, but buildbot-worker {worker_version} is installed "
            f"(pip install 'buildbot-worker~={install_version}')"
        ):
            self.createWorker('bot', configured=False)
