# This file is part of Buildbot. Buildbot is free software: you can
# redistribute it and/or modify it under the terms of the GNU General Public
# License as published by the Free Software Foundation, version 2.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program; if not, write to the Free Software Foundation, Inc., 51
# Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
#
# Copyright Buildbot Team Members

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any
from typing import NoReturn
from unittest import mock

from twisted.internet import defer
from twisted.internet.address import IPv4Address
from twisted.spread import pb as twisted_pb
from twisted.spread.pb import RemoteReference
from twisted.trial import unittest

from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import protocols as util_protocols
from buildbot.worker.protocols import base
from buildbot.worker.protocols import pb

if TYPE_CHECKING:
    from twisted.internet.defer import Deferred


class TestListener(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)

    def makeListener(self) -> pb.Listener:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        return listener

    def test_constructor(self) -> None:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        self.assertEqual(listener.master, self.master)
        self.assertEqual(listener._registrations, {})

    async def test_updateRegistration_simple(self) -> None:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        reg = await listener.updateRegistration('example', 'pass', 'tcp:1234')
        self.assertEqual(self.master.pbmanager._registrations, [('tcp:1234', 'example', 'pass')])
        self.assertEqual(listener._registrations['example'], ('pass', 'tcp:1234', reg))

    async def test_updateRegistration_pass_changed(self) -> None:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        await listener.updateRegistration('example', 'pass', 'tcp:1234')
        reg1 = await listener.updateRegistration('example', 'pass1', 'tcp:1234')
        self.assertEqual(listener._registrations['example'], ('pass1', 'tcp:1234', reg1))
        self.assertEqual(self.master.pbmanager._unregistrations, [('tcp:1234', 'example')])

    async def test_updateRegistration_port_changed(self) -> None:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        await listener.updateRegistration('example', 'pass', 'tcp:1234')
        reg1 = await listener.updateRegistration('example', 'pass', 'tcp:4321')
        self.assertEqual(listener._registrations['example'], ('pass', 'tcp:4321', reg1))
        self.assertEqual(self.master.pbmanager._unregistrations, [('tcp:1234', 'example')])

    async def test_create_connection(self) -> None:
        listener = pb.Listener(self.master)  # type: ignore[arg-type]
        worker = mock.Mock()
        worker.workername = 'test'
        mind = mock.Mock(spec=RemoteReference)
        mind.broker = mock.Mock()

        await listener.updateRegistration('example', 'pass', 'tcp:1234')
        await self.master.workers.register(worker)
        conn = await listener._create_connection(mind, worker.workername)  # type: ignore[var-annotated]

        mind.broker.transport.setTcpKeepAlive.assert_called_with(1)
        self.assertIsInstance(conn, pb.Connection)


class TestConnectionApi(
    util_protocols.ConnectionInterfaceTest, TestReactorMixin, unittest.TestCase
):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.conn = pb.Connection(self.master, mock.Mock(), mock.Mock())  # type: ignore[arg-type]


class TestConnection(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.mind = mock.Mock(spec=RemoteReference)
        self.mind.callRemote.return_value = defer.succeed(None)
        self.mind.broker = mock.Mock(disconnected=False)
        self.worker = mock.Mock()

    def test_constructor(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]

        self.assertEqual(conn.mind, self.mind)
        self.assertEqual(conn.master, self.master)
        self.assertEqual(conn.worker, self.worker)

    async def test_attached(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        att = await conn.attached(self.mind)

        self.worker.attached.assert_called_with(conn)
        self.assertEqual(att, conn)

        self.reactor.pump([10] * 361)
        expected_call = [
            mock.call('print', message="keepalive"),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_call)

        conn.detached(self.mind)
        await conn.waitShutdown()

    async def test_detached(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        await conn.attached(self.mind)
        conn.detached(self.mind)

        self.assertEqual(conn.keepalive_timer, None)
        self.assertEqual(conn.mind, None)
        await conn.waitShutdown()

    async def test_attached_connection_lost(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        on_disconnect = mock.Mock()
        conn.notifyOnDisconnect(on_disconnect)

        def lose_connection(conn: pb.Connection) -> None:
            self.mind.broker.disconnected = True

        self.worker.attached.side_effect = lose_connection
        await self.assertFailure(conn.attached(self.mind), twisted_pb.Error)
        on_disconnect.assert_not_called()

        self.reactor.advance(0)
        self.assertEqual(conn.mind, None)
        on_disconnect.assert_called_once_with()
        await conn.waitShutdown()

    async def test_attached_failed(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        on_disconnect = mock.Mock()
        conn.notifyOnDisconnect(on_disconnect)
        self.worker.attached.side_effect = RuntimeError("rejected")

        await self.assertFailure(conn.attached(self.mind), RuntimeError)
        on_disconnect.assert_not_called()

        (lost,), _ = self.mind.broker.notifyOnDisconnect.call_args
        lost()
        on_disconnect.assert_called_once_with()
        await conn.waitShutdown()

    def test_loseConnection(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        conn.loseConnection()

        self.assertEqual(conn.keepalive_timer, None)
        assert conn.mind is not None
        conn.mind.broker.transport.abortConnection.assert_called_with()

    def test_loseConnection_lost(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        self.mind.broker.disconnected = True
        conn.loseConnection()

        self.mind.broker.transport.abortConnection.assert_not_called()

    async def test_remotePrint(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        await conn.remotePrint(message='test')
        assert conn.mind is not None
        conn.mind.callRemote.assert_called_with('print', message='test')  # type: ignore[attr-defined]

    async def test_remoteGetWorkerInfo_slave(self) -> None:
        def side_effect(*args: Any, **kwargs: Any) -> Deferred[Any] | None:
            if args[0] == 'getWorkerInfo':
                return defer.fail(
                    twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)
                )
            if args[0] == 'getSlaveInfo':
                return defer.succeed({'info': 'test'})
            if args[0] == 'getCommands':
                return defer.succeed({'x': 1, 'y': 2})
            if args[0] == 'getVersion':
                return defer.succeed('TheVersion')
            return None

        self.mind.callRemote.side_effect = side_effect
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        info = await conn.remoteGetWorkerInfo()

        r = {'info': 'test', 'worker_commands': {'y': 2, 'x': 1}, 'version': 'TheVersion'}
        self.assertEqual(info, r)
        expected_calls = [
            mock.call('getWorkerInfo'),
            mock.call(
                'print',
                message='buildbot-slave detected, failing back to deprecated buildslave API. '
                '(Ignoring missing getWorkerInfo method.)',
            ),
            mock.call('getSlaveInfo'),
            mock.call('getCommands'),
            mock.call('getVersion'),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

    async def test_remoteGetWorkerInfo_slave_2_16(self) -> None:
        """In buildslave 2.16 all information about worker is retrieved in
        a single getSlaveInfo() call."""

        def side_effect(*args: Any, **kwargs: Any) -> Deferred[Any] | None:
            if args[0] == 'getWorkerInfo':
                return defer.fail(
                    twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)
                )
            if args[0] == 'getSlaveInfo':
                return defer.succeed({
                    'info': 'test',
                    'slave_commands': {'x': 1, 'y': 2},
                    'version': 'TheVersion',
                })
            if args[0] == 'print':
                return None
            raise ValueError(f"Command unknown: {args}")

        self.mind.callRemote.side_effect = side_effect
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        info = await conn.remoteGetWorkerInfo()

        r = {'info': 'test', 'worker_commands': {'y': 2, 'x': 1}, 'version': 'TheVersion'}
        self.assertEqual(info, r)
        expected_calls = [
            mock.call('getWorkerInfo'),
            mock.call(
                'print',
                message='buildbot-slave detected, failing back to deprecated buildslave API. '
                '(Ignoring missing getWorkerInfo method.)',
            ),
            mock.call('getSlaveInfo'),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

    async def test_remoteGetWorkerInfo_worker(self) -> None:
        def side_effect(*args: Any, **kwargs: Any) -> Deferred[Any] | None:
            if args[0] == 'getWorkerInfo':
                return defer.succeed({
                    'info': 'test',
                    'worker_commands': {'y': 2, 'x': 1},
                    'version': 'TheVersion',
                })
            raise ValueError(f"Command unknown: {args}")

        self.mind.callRemote.side_effect = side_effect
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        info = await conn.remoteGetWorkerInfo()

        r = {'info': 'test', 'worker_commands': {'y': 2, 'x': 1}, 'version': 'TheVersion'}
        self.assertEqual(info, r)
        expected_calls = [mock.call('getWorkerInfo')]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

    async def test_remoteGetWorkerInfo_getWorkerInfo_fails(self) -> None:
        def side_effect(*args: Any, **kwargs: Any) -> Deferred[Any] | None:
            if args[0] == 'getWorkerInfo':
                return defer.fail(
                    twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)
                )
            if args[0] == 'getSlaveInfo':
                return defer.fail(
                    twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)
                )
            if args[0] == 'getCommands':
                return defer.succeed({'x': 1, 'y': 2})
            if args[0] == 'getVersion':
                return defer.succeed('TheVersion')
            if args[0] == 'print':
                return None
            raise ValueError(f"Command unknown: {args}")

        self.mind.callRemote.side_effect = side_effect
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        info = await conn.remoteGetWorkerInfo()

        r = {'worker_commands': {'y': 2, 'x': 1}, 'version': 'TheVersion'}
        self.assertEqual(info, r)
        expected_calls = [
            mock.call('getWorkerInfo'),
            mock.call(
                'print',
                message='buildbot-slave detected, failing back to deprecated buildslave API. '
                '(Ignoring missing getWorkerInfo method.)',
            ),
            mock.call('getSlaveInfo'),
            mock.call('getCommands'),
            mock.call('getVersion'),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

    async def test_remoteGetWorkerInfo_no_info(self) -> None:
        # All remote commands tried in remoteGetWorkerInfo are unavailable.
        # This should be real old worker...
        def side_effect(*args: Any, **kwargs: Any) -> Deferred[Any] | None:
            if args[0] == 'print':
                return None
            return defer.fail(
                twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)
            )

        self.mind.callRemote.side_effect = side_effect
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        info = await conn.remoteGetWorkerInfo()

        r: dict[Any, Any] = {}
        self.assertEqual(info, r)
        expected_calls = [
            mock.call('getWorkerInfo'),
            mock.call(
                'print',
                message='buildbot-slave detected, failing back to deprecated buildslave API. '
                '(Ignoring missing getWorkerInfo method.)',
            ),
            mock.call('getSlaveInfo'),
            mock.call('getCommands'),
            mock.call('getVersion'),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

    async def test_remoteSetBuilderList(self) -> None:
        builders = ['builder1', 'builder2']
        self.mind.callRemote.return_value = defer.succeed(builders)
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        r = await conn.remoteSetBuilderList(builders)  # type: ignore[arg-type]

        self.assertEqual(r, builders)
        self.assertEqual(conn.builders, builders)
        self.mind.callRemote.assert_called_with('setBuilderList', builders)

    async def test_remoteStartCommand(self) -> None:
        builders = ['builder']
        mock_builder = mock.Mock()
        mock_builder.callRemote.return_value = defer.succeed(None)
        ret_val = {'builder': mock_builder}
        self.mind.callRemote.return_value = defer.succeed(ret_val)
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        await conn.remoteSetBuilderList(builders)  # type: ignore[arg-type]

        RCInstance = base.RemoteCommandImpl()
        builder_name = "builder"
        commandID = None
        remote_command = "command"
        args = {"args": 'args'}

        await conn.remoteStartCommand(RCInstance, builder_name, commandID, remote_command, args)

        callargs = ret_val['builder'].callRemote.call_args_list[0][0]
        callargs_without_rc = (callargs[0], callargs[2], callargs[3], callargs[4])
        self.assertEqual(callargs_without_rc, ('startCommand', commandID, remote_command, args))
        self.assertIsInstance(callargs[1], pb.RemoteCommand)
        self.assertEqual(callargs[1].impl, RCInstance)

    async def test_do_keepalive(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        await conn._do_keepalive()

        self.mind.callRemote.assert_called_with('print', message="keepalive")

    async def test_remoteShutdown(self) -> None:
        self.mind.callRemote.return_value = defer.succeed(None)
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        # note that we do not test the "old way", as it is now *very* old.
        await conn.remoteShutdown()

        self.mind.callRemote.assert_called_with('shutdown')

    async def test_remoteStartBuild(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        mock_builder = mock.Mock()
        mock_builder.callRemote.return_value = defer.succeed(None)
        builders = {'builder': mock_builder}
        self.mind.callRemote.return_value = defer.succeed(builders)
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        await conn.remoteSetBuilderList(builders)  # type: ignore[arg-type]

        await conn.remoteStartBuild('builder')

        builders['builder'].callRemote.assert_called_with('startBuild')

    async def test_startStopKeepaliveTimer(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        conn.startKeepaliveTimer()

        self.mind.callRemote.assert_not_called()
        self.reactor.pump([10] * 361)
        expected_call = [
            mock.call('print', message="keepalive"),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_call)

        self.reactor.pump([10] * 361)
        expected_calls = [
            mock.call('print', message="keepalive"),
            mock.call('print', message="keepalive"),
        ]
        self.assertEqual(self.mind.callRemote.call_args_list, expected_calls)

        conn.stopKeepaliveTimer()
        await conn.waitShutdown()

    def test_perspective_shutdown(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        conn.perspective_shutdown()

        conn.worker.shutdownRequested.assert_called_with()  # type: ignore[attr-defined]
        conn.worker.messageReceivedFromWorker.assert_called_with()  # type: ignore[attr-defined]

    def test_perspective_keepalive(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        conn.perspective_keepalive()

        conn.worker.messageReceivedFromWorker.assert_called_with()  # type: ignore[attr-defined]

    def test_get_peer(self) -> None:
        conn = pb.Connection(self.master, self.worker, self.mind)  # type: ignore[arg-type]
        assert conn.mind is not None
        conn.mind.broker.transport.getPeer.return_value = IPv4Address(
            "TCP",
            "ip",
            "port",  # type: ignore[arg-type]
        )
        self.assertEqual(conn.get_peer(), "ip:port")


class Test_wrapRemoteException(unittest.TestCase):
    def test_raises_NoSuchMethod(self) -> None:
        def f() -> NoReturn:
            with pb._wrapRemoteException():
                raise twisted_pb.RemoteError('twisted.spread.flavors.NoSuchMethod', None, None)

        with self.assertRaises(pb._NoSuchMethod):
            f()

    def test_raises_unknown(self) -> None:
        class Error(Exception):
            pass

        def f() -> NoReturn:
            with pb._wrapRemoteException():
                raise Error()

        with self.assertRaises(Error):
            f()

    def test_raises_RemoteError(self) -> None:
        def f() -> NoReturn:
            with pb._wrapRemoteException():
                raise twisted_pb.RemoteError('twisted.spread.flavors.ProtocolError', None, None)

        with self.assertRaises(twisted_pb.RemoteError):
            f()
