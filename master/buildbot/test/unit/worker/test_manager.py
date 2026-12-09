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
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest
from zope.interface import implementer

from buildbot import interfaces
from buildbot.process import botmaster
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.util import service
from buildbot.worker import manager as workermanager

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


@implementer(interfaces.IWorker)
class FakeWorker(service.BuildbotService):
    reconfig_count = 0

    def __init__(self, workername: str) -> None:
        super().__init__(name=workername)

    def reconfigService(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.reconfig_count += 1
        self.configured = True
        return defer.succeed(None)

    @property
    def workername(self) -> str:
        return self.name  # type: ignore[return-value]


class FakeWorker2(FakeWorker):
    pass


class TestWorkerManager(TestReactorMixin, unittest.TestCase):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = yield fakemaster.make_master(self, wantMq=True, wantData=True)
        self.master.mq = self.master.mq
        self.workers = workermanager.WorkerManager(self.master)
        yield self.workers.setServiceParent(self.master)
        # workers expect a botmaster as well as a manager.
        self.master.botmaster.disownServiceParent()
        self.botmaster = botmaster.BotMaster()
        self.master.botmaster = self.botmaster
        yield self.master.botmaster.setServiceParent(self.master)

        self.new_config = mock.Mock()
        yield self.workers.startService()
        self.addCleanup(self.workers.stopService)

    @defer.inlineCallbacks
    def test_reconfigServiceWorkers_add_remove(self) -> InlineCallbacksType[None]:
        worker = FakeWorker('worker1')
        self.new_config.workers = [worker]

        yield self.workers.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertIdentical(worker.parent, self.workers)
        self.assertEqual(self.workers.workers, {'worker1': worker})

        self.new_config.workers = []

        self.assertEqual(worker.running, True)
        yield self.workers.reconfigServiceWithBuildbotConfig(self.new_config)

        self.assertEqual(worker.running, False)

    @defer.inlineCallbacks
    def test_reconfigServiceWorkers_reconfig(self) -> InlineCallbacksType[None]:
        worker = FakeWorker('worker1')
        yield worker.setServiceParent(self.workers)
        worker.parent = self.master
        worker.manager = self.workers  # type: ignore[attr-defined]
        worker.botmaster = self.master.botmaster  # type: ignore[attr-defined]

        worker_new = FakeWorker('worker1')
        self.new_config.workers = [worker_new]

        yield self.workers.reconfigServiceWithBuildbotConfig(self.new_config)

        # worker was not replaced..
        self.assertIdentical(self.workers.workers['worker1'], worker)

    @defer.inlineCallbacks
    def test_reconfigServiceWorkers_class_changes(self) -> InlineCallbacksType[None]:
        worker = FakeWorker('worker1')
        yield worker.setServiceParent(self.workers)

        worker_new = FakeWorker2('worker1')
        self.new_config.workers = [worker_new]

        yield self.workers.reconfigServiceWithBuildbotConfig(self.new_config)

        # worker *was* replaced (different class)
        self.assertIdentical(self.workers.workers['worker1'], worker_new)

    @defer.inlineCallbacks
    def test_newConnection_remoteGetWorkerInfo_failure(self) -> InlineCallbacksType[None]:
        class Error(RuntimeError):
            pass

        conn = mock.Mock()
        conn.remoteGetWorkerInfo = mock.Mock(return_value=defer.fail(Error()))
        with self.assertRaises(Error):
            yield self.workers.newConnection(conn, "worker")

    @defer.inlineCallbacks
    def test_newConnection_arbitrates_connection_accepted_meanwhile(
        self,
    ) -> InlineCallbacksType[None]:
        workerInfo: defer.Deferred[dict[str, str]] = defer.Deferred()
        first = mock.Mock()
        first.remoteGetWorkerInfo = mock.Mock(return_value=workerInfo)
        d = self.workers.newConnection(first, "worker")

        second = mock.Mock()
        second.remotePrint = mock.Mock(return_value=defer.succeed(None))
        second.remoteGetWorkerInfo = mock.Mock(return_value=defer.succeed({}))
        yield self.workers.newConnection(second, "worker")

        # the second connection answers the ping: reject the first one
        workerInfo.callback({})
        with self.assertRaisesRegex(RuntimeError, "rejecting duplicate worker"):
            yield d
        self.assertIs(self.workers.connections["worker"], second)

    async def test_newConnection_lost_connection_keeps_its_replacement(self) -> None:
        first = mock.Mock()
        first.remotePrint = mock.Mock(return_value=defer.succeed(None))
        first.remoteGetWorkerInfo = mock.Mock(return_value=defer.succeed({}))
        await self.workers.newConnection(first, "worker")
        (removeFirst,) = first.notifyOnDisconnect.call_args.args

        # the first connection is lost: it fails the ping of the second one
        first.remotePrint = mock.Mock(return_value=defer.fail(ConnectionError("lost")))
        second = mock.Mock()
        second.remotePrint = mock.Mock(return_value=defer.succeed(None))
        second.remoteGetWorkerInfo = mock.Mock(return_value=defer.succeed({}))
        await self.workers.newConnection(second, "worker")

        removeFirst()
        self.assertIs(self.workers.connections["worker"], second)
