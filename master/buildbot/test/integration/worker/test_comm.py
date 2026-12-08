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
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

import twisted
from packaging.version import parse as parse_version
from twisted.cred import credentials
from twisted.internet import defer
from twisted.internet import reactor
from twisted.internet import task
from twisted.internet.endpoints import clientFromString
from twisted.python import log
from twisted.spread import pb
from twisted.trial import unittest

import buildbot
from buildbot import config
from buildbot import worker
from buildbot.process import botmaster
from buildbot.process import builder
from buildbot.process import factory
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.util.eventual import eventually
from buildbot.util.twisted import async_to_deferred
from buildbot.worker import manager as workermanager
from buildbot.worker.protocols.manager.pb import PBManager

if TYPE_CHECKING:
    from collections.abc import Callable

    from buildbot.util.twisted import InlineCallbacksType
    from buildbot.worker.base import AbstractWorker
    from buildbot.worker.protocols.pb import Connection


PKI_DIR = Path(__file__).parents[1] / "pki"


class FakeWorkerForBuilder(pb.Referenceable):
    """
    Fake worker-side WorkerForBuilder object
    """


class FakeWorkerWorker(pb.Referenceable):
    """
    Fake worker-side Worker object

    @ivar master_persp: remote perspective on the master
    """

    def __init__(self, callWhenBuilderListSet: Callable[[], None]) -> None:
        self.callWhenBuilderListSet = callWhenBuilderListSet
        self.master_persp: pb.RemoteReference | None = None
        self._detach_deferreds: list[defer.Deferred[None]] = []
        self._detached = False

    def waitForDetach(self) -> defer.Deferred[None]:
        if self._detached:
            return defer.succeed(None)
        d: defer.Deferred[None] = defer.Deferred()
        self._detach_deferreds.append(d)
        return d

    def setMasterPerspective(self, persp: pb.RemoteReference) -> None:
        self.master_persp = persp
        # clear out master_persp on disconnect

        def clear_persp() -> None:
            self.master_persp = None

        persp.broker.notifyOnDisconnect(clear_persp)

        def fire_deferreds() -> None:
            self._detached = True
            deferreds = self._detach_deferreds
            self._detach_deferreds = None  # type: ignore[assignment]
            for d in deferreds:
                d.callback(None)

        persp.broker.notifyOnDisconnect(fire_deferreds)

    def remote_print(self, message: str) -> None:
        log.msg(f"WORKER-SIDE: remote_print({message!r})")

    def remote_getWorkerInfo(self) -> dict[str, Any]:
        return {
            'info': 'here',
            'worker_commands': {
                'x': 1,
            },
            'numcpus': 1,
            'none': None,
            'os_release': b'\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode(),
            b'\xe3\x83\xaa\xe3\x83\xaa\xe3\x83\xbc\xe3\x82\xb9\xe3'
            b'\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode(): b'\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode(),
        }

    def remote_getVersion(self) -> str:
        return buildbot.version

    def remote_getCommands(self) -> dict[str, int]:
        return {'x': 1}

    def remote_setBuilderList(
        self, builder_info: list[tuple[str, str]]
    ) -> dict[str, FakeWorkerForBuilder]:
        builder_names = [n for n, dir in builder_info]
        slbuilders = [FakeWorkerForBuilder() for n in builder_names]
        eventually(self.callWhenBuilderListSet)
        return dict(zip(builder_names, slbuilders))


class FakeBuilder(builder.Builder):
    def attached(  # type: ignore[override]
        self, worker: AbstractWorker, commands: dict[str, str] | None
    ) -> defer.Deferred[None]:
        return defer.succeed(None)

    def detached(self, worker: AbstractWorker) -> None:
        pass

    def getOldestRequestTime(self) -> int:  # type: ignore[override]
        return 0

    def maybeStartBuild(self) -> defer.Deferred[None]:  # type: ignore[override]
        return defer.succeed(None)


class MyWorker(worker.Worker):
    def attached(self, conn: Connection) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.detach_d: defer.Deferred[None] = defer.Deferred()
        return super().attached(conn)  # type: ignore[return-value]

    @async_to_deferred
    async def detached(self) -> None:
        await super().detached()
        d = self.detach_d
        self.detach_d = None  # type: ignore[assignment]
        d.callback(None)


class TestWorkerComm(TestReactorMixin, unittest.TestCase):
    """
    Test handling of connections from workers as integrated with
     - Twisted Spread
     - real TCP connections.
     - PBManager

    @ivar master: fake build master
    @ivar pbamanger: L{PBManager} instance
    @ivar botmaster: L{BotMaster} instance
    @ivar worker: master-side L{Worker} instance
    @ivar workerworker: worker-side L{FakeWorkerWorker} instance
    @ivar port: TCP port to connect to
    @ivar server_connection_string: description string for the server endpoint
    @ivar client_connection_string_tpl: description string template for the client
                                endpoint (expects to passed 'port')
    @ivar endpoint: endpoint controlling the outbound connection
                    from worker to master
    """

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = yield fakemaster.make_master(self, wantMq=True, wantData=True, wantDb=True)

        # set the worker port to a loopback address with unspecified
        # port
        self.pbmanager = self.master.pbmanager = PBManager()
        yield self.pbmanager.setServiceParent(self.master)

        # remove the fakeServiceParent from fake service hierarchy, and replace
        # by a real one
        yield self.master.workers.disownServiceParent()
        self.workers = self.master.workers = workermanager.WorkerManager(self.master)
        yield self.workers.setServiceParent(self.master)

        self.botmaster = botmaster.BotMaster()
        yield self.botmaster.setServiceParent(self.master)

        self.master.botmaster = self.botmaster
        self.master.data.updates.workerConfigured = lambda *a, **k: None
        yield self.master.startService()

        self.buildworker = None
        self.port = None
        self.workerworker = None
        self.endpoint = None
        self.broker = None
        self._detach_deferreds: list[defer.Deferred[None]] = []

        # patch in our FakeBuilder for the regular Builder class
        self.patch(botmaster, 'Builder', FakeBuilder)

        self.server_connection_string = "tcp:0:interface=127.0.0.1"
        self.client_connection_string_tpl = "tcp:host=127.0.0.1:port={port}"

        @defer.inlineCallbacks
        def cleanup() -> InlineCallbacksType[None]:
            if self.broker:
                del self.broker
            if self.endpoint:
                del self.endpoint
            deferreds = [
                *self._detach_deferreds,
                self.pbmanager.stopService(),
                self.botmaster.stopService(),
                self.workers.stopService(),
            ]

            # if the worker is still attached, wait for it to detach, too
            if self.buildworker and self.buildworker.detach_d:
                deferreds.append(self.buildworker.detach_d)

            yield defer.gatherResults(deferreds, consumeErrors=True)

        self.addCleanup(cleanup)

    @defer.inlineCallbacks
    def addWorker(self, **kwargs: Any) -> InlineCallbacksType[None]:
        """
        Create a master-side worker instance and add it to the BotMaster

        @param **kwargs: arguments to pass to the L{Worker} constructor.
        """
        self.buildworker = MyWorker("testworker", "pw", **kwargs)  # type: ignore[assignment]

        # reconfig the master to get it set up
        new_config = self.master.config
        new_config.protocols = {"pb": {"port": self.server_connection_string}}
        new_config.workers = [self.buildworker]
        new_config.builders = [
            config.BuilderConfig(
                name='bldr', workername='testworker', factory=factory.BuildFactory()
            )
        ]

        yield self.botmaster.reconfigServiceWithBuildbotConfig(new_config)
        yield self.workers.reconfigServiceWithBuildbotConfig(new_config)

        # as part of the reconfig, the worker registered with the pbmanager, so
        # get the port it was assigned
        self.port = self.buildworker.registration.getPBPort()  # type: ignore[attr-defined]

    def connectWorker(self, waitForBuilderList: bool = True) -> defer.Deferred[FakeWorkerWorker]:
        """
        Connect a worker the master via PB

        @param waitForBuilderList: don't return until the setBuilderList has
        been called
        @returns: L{FakeWorkerWorker} and a Deferred that will fire when it
        is detached; via deferred
        """
        factory = pb.PBClientFactory()
        creds = credentials.UsernamePassword(b"testworker", b"pw")
        setBuilderList_d: defer.Deferred[None] = defer.Deferred()
        workerworker = FakeWorkerWorker(lambda: setBuilderList_d.callback(None))

        login_d = factory.login(creds, workerworker)

        @login_d.addCallback
        def logged_in(persp: pb.RemoteReference) -> FakeWorkerWorker:
            workerworker.setMasterPerspective(persp)

            # set up to hear when the worker side disconnects
            workerworker.detach_d = defer.Deferred()  # type: ignore[attr-defined]
            persp.broker.notifyOnDisconnect(lambda: workerworker.detach_d.callback(None))  # type: ignore[attr-defined]
            self._detach_deferreds.append(workerworker.detach_d)  # type: ignore[attr-defined]

            return workerworker

        self.endpoint = clientFromString(
            reactor, self.client_connection_string_tpl.format(port=self.port)
        )
        connected_d = self.endpoint.connect(factory)  # type: ignore[attr-defined]

        dlist = [connected_d, login_d]
        if waitForBuilderList:
            dlist.append(setBuilderList_d)

        d = defer.DeferredList(dlist, consumeErrors=True, fireOnOneErrback=True)
        return d.addCallback(lambda _: workerworker)

    def workerSideDisconnect(self, worker: FakeWorkerWorker) -> None:
        """Disconnect from the worker side"""
        worker.master_persp.broker.transport.loseConnection()  # type: ignore[union-attr]

    @defer.inlineCallbacks
    def connectWorkerLostWhileAttaching(
        self, release: defer.Deferred[None]
    ) -> InlineCallbacksType[None]:
        """
        Connect a worker, and lose the connection while the master attaches
        it, held in its database update as by a slow database

        @param release: the Deferred to fire to let the attach go on
        """
        workerConnected = self.master.data.updates.workerConnected
        held: defer.Deferred[None] = defer.Deferred()

        def holdFirstWorkerConnected(**kwargs: Any) -> defer.Deferred[None]:
            if held.called:
                return workerConnected(**kwargs)
            held.callback(None)
            return release.addCallback(lambda _: workerConnected(**kwargs))

        self.patch(self.master.data.updates, 'workerConnected', holdFirstWorkerConnected)

        client_factory = pb.PBClientFactory()
        login_d = client_factory.login(
            credentials.UsernamePassword(b"testworker", b"pw"), FakeWorkerWorker(lambda: None)
        )
        endpoint = clientFromString(
            reactor, self.client_connection_string_tpl.format(port=self.port)
        )
        broker = yield endpoint.connect(client_factory)
        yield held

        lost: defer.Deferred[None] = defer.Deferred()
        self.buildworker.conn.mind.broker.notifyOnDisconnect(lambda: lost.callback(None))  # type: ignore[attr-defined]
        broker.transport.loseConnection()
        yield lost
        # let the master finish handling the lost connection
        yield task.deferLater(reactor, 0, lambda: None)  # type: ignore[arg-type]
        yield self.assertFailure(login_d, pb.PBConnectionLost)

    @defer.inlineCallbacks
    def test_connect_disconnect(self) -> InlineCallbacksType[None]:
        """Test a single worker connecting and disconnecting."""
        yield self.addWorker()

        # connect
        worker = yield self.connectWorker()

        # disconnect
        self.workerSideDisconnect(worker)

        # wait for the resulting detach
        yield worker.waitForDetach()

    def useTls(self) -> None:
        """Use TLS or SSL endpoints.

        According to the deprecation note for the SSL client endpoint,
        the TLS endpoint is supported from Twistd 16.0.

        TODO add certificate verification (also will require some conditionals
        on various versions, including PyOpenSSL, service_identity. The CA used
        to generate the testing cert is in ``PKI_DIR/ca``
        """

        def escape_colon(path: str) -> str:
            # on windows we can't have \ as it serves as the escape character for :
            return path.replace('\\', '/').replace(':', '\\:')

        self.server_connection_string = (
            "ssl:port=0:certKey={pub}:privateKey={priv}:" + "interface=127.0.0.1"
        ).format(
            pub=escape_colon(os.path.join(PKI_DIR, '127.0.0.1.crt')),
            priv=escape_colon(os.path.join(PKI_DIR, '127.0.0.1.key')),
        )
        self.client_connection_string_tpl = "ssl:host=127.0.0.1:port={port}"

    @defer.inlineCallbacks
    def test_tls_connect_disconnect(self) -> InlineCallbacksType[None]:
        """Test with TLS or SSL endpoint."""
        self.useTls()
        yield self.addWorker()

        # connect
        worker = yield self.connectWorker()

        # disconnect
        self.workerSideDisconnect(worker)

        # wait for the resulting detach
        yield worker.waitForDetach()

    @defer.inlineCallbacks
    def test_worker_info(self) -> InlineCallbacksType[None]:
        yield self.addWorker()
        worker = yield self.connectWorker()
        props = self.buildworker.info  # type: ignore[attr-defined]
        # check worker info passing
        self.assertEqual(props.getProperty("info"), "here")
        # check worker info passing with UTF-8
        self.assertEqual(
            props.getProperty("os_release"), b'\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode()
        )
        self.assertEqual(
            props.getProperty(
                b'\xe3\x83\xaa\xe3\x83\xaa\xe3\x83\xbc\xe3\x82'
                b'\xb9\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode()
            ),
            b'\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88'.decode(),
        )
        self.assertEqual(props.getProperty("none"), None)
        self.assertEqual(props.getProperty("numcpus"), 1)

        self.workerSideDisconnect(worker)
        yield worker.waitForDetach()

    @defer.inlineCallbacks
    def test_connect_while_lost_connection_attaching(self) -> InlineCallbacksType[None]:
        """A worker that connects while the master still attaches its lost
        connection is disconnected, and attaches when it connects again. Over
        TLS, where aborting the lost connection would fail."""
        self.useTls()
        yield self.addWorker()
        release: defer.Deferred[None] = defer.Deferred()
        yield self.connectWorkerLostWhileAttaching(release)
        detached_d = self.buildworker.conn.wait_shutdown_started()  # type: ignore[attr-defined]

        # the master cannot attach this connection yet
        d = self.connectWorker(waitForBuilderList=False)
        yield self.assertFailure(d, defer.FirstError)
        self.assertEqual(len(self.flushLoggedErrors(AssertionError)), 1)

        release.callback(None)
        yield detached_d

        worker = yield self.connectWorker()
        self.workerSideDisconnect(worker)
        yield worker.waitForDetach()

        self.assertEqual(len(self.flushLoggedErrors(pb.DeadReferenceError)), 1)
        if parse_version(twisted.__version__) < parse_version("24.10.0"):
            # Twisted 24.7 cannot send the login failure of the lost connection
            self.assertEqual(len(self.flushLoggedErrors(KeyError)), 1)

    @defer.inlineCallbacks
    def _test_duplicate_worker(self) -> InlineCallbacksType[None]:
        yield self.addWorker()

        # connect first worker
        worker1 = yield self.connectWorker()

        # connect second worker; this should fail
        try:
            yield self.connectWorker(waitForBuilderList=False)
            connect_failed = False
        except Exception:
            connect_failed = True
        self.assertTrue(connect_failed)

        # disconnect both and wait for that to percolate
        self.workerSideDisconnect(worker1)

        yield worker1.waitForDetach()

        # flush the exception logged for this on the master
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)

    @defer.inlineCallbacks
    def _test_duplicate_worker_old_dead(self) -> InlineCallbacksType[None]:
        yield self.addWorker()

        # connect first worker
        worker1 = yield self.connectWorker()

        # monkeypatch that worker to fail with PBConnectionLost when its
        # remote_print method is called
        def remote_print(message: str) -> None:
            worker1.master_persp.broker.transport.loseConnection()
            raise pb.PBConnectionLost("fake!")

        worker1.remote_print = remote_print

        # connect second worker; this should succeed, and the old worker
        # should be disconnected.
        worker2 = yield self.connectWorker()

        # disconnect both and wait for that to percolate
        self.workerSideDisconnect(worker2)

        yield worker1.waitForDetach()

        # flush the exception logged for this on the worker
        self.assertEqual(len(self.flushLoggedErrors(pb.PBConnectionLost)), 1)
