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

import gc
import multiprocessing
import os
import shutil
import weakref
from typing import TYPE_CHECKING
from typing import cast

from twisted.internet import defer
from twisted.internet import reactor
from twisted.internet import task
from twisted.python import failure
from twisted.python import log
from twisted.trial import unittest

import buildbot_worker
from buildbot_worker import base
from buildbot_worker import pb
from buildbot_worker.commands.base import Command
from buildbot_worker.test.fake.remote import FakeRemote
from buildbot_worker.test.fake.runprocess import Expect
from buildbot_worker.test.util import command
from buildbot_worker.util.twisted import async_to_deferred

try:
    from unittest import mock
except ImportError:
    from unittest import mock

if TYPE_CHECKING:
    from typing import Any
    from typing import Iterable
    from typing import Sequence

    from twisted.internet.interfaces import IReactorTime


class TestBot(unittest.TestCase):
    def setUp(self) -> None:
        self.basedir = os.path.abspath("basedir")
        if os.path.exists(self.basedir):
            shutil.rmtree(self.basedir)
        os.makedirs(self.basedir)

        # create test-release-file
        with open(f"{self.basedir}/test-release-file", "w") as fout:
            fout.write("""
# unit test release file
OS_NAME="Test"
VERSION="1.0"
ID=test
ID_LIKE=generic
PRETTY_NAME="Test 1.0 Generic"
VERSION_ID="1"
""")
        self.real_bot = pb.BotPbLike(self.basedir)
        self.real_bot.setOsReleaseFile(f"{self.basedir}/test-release-file")
        self.real_bot.startService()
        self.addCleanup(self.real_bot.stopService)

        self.bot = FakeRemote(self.real_bot)

    def tearDown(self) -> None:
        if os.path.exists(self.basedir):
            shutil.rmtree(self.basedir)

    @async_to_deferred
    async def test_getCommands(self) -> None:
        cmds = await self.bot.callRemote("getCommands")

        # just check that 'shell' is present..
        self.assertTrue('shell' in cmds)

    @async_to_deferred
    async def test_getVersion(self) -> None:
        vers = await self.bot.callRemote("getVersion")

        self.assertEqual(vers, buildbot_worker.version)

    @async_to_deferred
    async def test_getWorkerInfo(self) -> None:
        infodir = os.path.join(self.basedir, "info")
        os.makedirs(infodir)
        with open(os.path.join(infodir, "admin"), "w") as f:
            f.write("testy!")
        with open(os.path.join(infodir, "foo"), "w") as f:
            f.write("bar")
        with open(os.path.join(infodir, "environ"), "w") as f:
            f.write("something else")

        info = await self.bot.callRemote("getWorkerInfo")

        # remove any os_ fields as they are dependent on the test environment
        info = {k: v for k, v in info.items() if not k.startswith("os_")}

        self.assertEqual(
            info,
            {
                "admin": 'testy!',
                "foo": 'bar',
                "environ": os.environ,
                "system": os.name,
                "basedir": self.basedir,
                "worker_commands": self.real_bot.remote_getCommands(),
                "version": self.real_bot.remote_getVersion(),
                "numcpus": multiprocessing.cpu_count(),
                "delete_leftover_dirs": False,
            },
        )

    @async_to_deferred
    async def test_getWorkerInfo_nodir(self) -> None:
        info = await self.bot.callRemote("getWorkerInfo")

        info = {k: v for k, v in info.items() if not k.startswith("os_")}

        self.assertEqual(
            set(info.keys()),
            set([
                'environ',
                'system',
                'numcpus',
                'basedir',
                'worker_commands',
                'version',
                'delete_leftover_dirs',
            ]),
        )

    @async_to_deferred
    async def test_getWorkerInfo_decode_error(self) -> None:
        infodir = os.path.join(self.basedir, "info")
        os.makedirs(infodir)
        with open(os.path.join(infodir, "admin"), "w") as f:
            f.write("testy!")
        with open(os.path.join(infodir, "foo"), "w") as f:
            f.write("bar")
        with open(os.path.join(infodir, "environ"), "w") as f:
            f.write("something else")
        # This will not be part of worker info
        with open(os.path.join(infodir, "binary"), "wb") as f:
            f.write(b"\x90")

        # patch the log.err, otherwise trial will think something *actually*
        # failed
        self.patch(log, "err", lambda f, x: None)

        info = await self.bot.callRemote("getWorkerInfo")

        # remove any os_ fields as they are dependent on the test environment
        info = {k: v for k, v in info.items() if not k.startswith("os_")}

        self.assertEqual(
            info,
            {
                "admin": 'testy!',
                "foo": 'bar',
                "environ": os.environ,
                "system": os.name,
                "basedir": self.basedir,
                "worker_commands": self.real_bot.remote_getCommands(),
                "version": self.real_bot.remote_getVersion(),
                "numcpus": multiprocessing.cpu_count(),
                "delete_leftover_dirs": False,
            },
        )

    def test_shutdown(self) -> defer.Deferred[Any]:
        d1: defer.Deferred[None] = defer.Deferred()
        self.patch(reactor, "stop", lambda: d1.callback(None))
        d2 = self.bot.callRemote("shutdown")
        # don't return until both the shutdown method has returned, and
        # reactor.stop has been called
        return defer.gatherResults([d1, d2], consumeErrors=True)


class FakeStep:
    "A fake master-side BuildStep that records its activities."

    def __init__(self) -> None:
        self.finished_d: defer.Deferred[None] = defer.Deferred()
        self.actions: list[list[Any]] = []

    def wait_for_finish(self) -> defer.Deferred[None]:
        return self.finished_d

    def remote_update(self, updates: Iterable[Sequence[Any]]) -> None:
        for update in updates:
            if 'elapsed' in update[0]:
                update[0]['elapsed'] = 1
        self.actions.append(["update", updates])

    def remote_complete(self, f: Any) -> None:
        self.actions.append(["complete", f])
        self.finished_d.callback(None)


class FakeMasterFile:
    "A fake for the master-side objects that file transfers read from and write to."

    def remote_read(self, length: int) -> bytes:
        return b''

    def remote_write(self, data: bytes) -> None:
        pass

    def remote_unpack(self) -> None:
        pass

    def remote_close(self) -> None:
        pass


class FakeRemoteCommand(FakeRemote):
    """
    A fake remote command that records its disconnect callbacks. The connection keeps a real
    RemoteReference alive until they are removed.
    """

    def __init__(self, original: object, disconnect_callbacks: list[Any]) -> None:
        super().__init__(original)
        self.disconnect_callbacks = disconnect_callbacks

    def notifyOnDisconnect(self, what: Any) -> None:
        self.disconnect_callbacks.append(what)

    def dontNotifyOnDisconnect(self, what: Any) -> None:
        self.disconnect_callbacks.remove(what)


class FakeBot(pb.BotPbLike):
    WorkerForBuilder = pb.WorkerForBuilderPbLike


class TestWorkerForBuilder(command.CommandTestMixin, unittest.TestCase):
    @async_to_deferred
    async def setUp(self) -> None:  # type: ignore[override]
        self.basedir = os.path.abspath("basedir")
        if os.path.exists(self.basedir):
            shutil.rmtree(self.basedir)
        os.makedirs(self.basedir)

        self.bot = FakeBot(self.basedir)
        self.bot.startService()
        self.addCleanup(self.bot.stopService)

        # get a WorkerForBuilder object from the bot and wrap it as a fake
        # remote
        builders = cast("dict[str, Any]", await self.bot.remote_setBuilderList([('wfb', 'wfb')]))
        self.wfb = FakeRemote(builders['wfb'])

        self.setUpCommand()

    def tearDown(self) -> None:
        if os.path.exists(self.basedir):
            shutil.rmtree(self.basedir)

    def test_print(self) -> defer.Deferred[Any]:
        return self.wfb.callRemote("print", "Hello, WorkerForBuilder.")

    def test_printWithCommand(self) -> defer.Deferred[Any]:
        self.wfb.original.command = Command(  # type: ignore[attr-defined]
            # FIXME: str passed to protocol_command?
            "builder",  # type: ignore[arg-type]
            "1",
            ["arg1", "arg2"],
        )
        return self.wfb.callRemote("print", "Hello again, WorkerForBuilder.")

    def test_setMaster(self) -> defer.Deferred[Any]:
        # not much to check here - what the WorkerForBuilder does with the
        # master is not part of the interface (and, in fact, it does very
        # little)
        return self.wfb.callRemote("setMaster", mock.Mock())

    def test_startBuild(self) -> defer.Deferred[Any]:
        return self.wfb.callRemote("startBuild")

    @async_to_deferred
    async def test_startCommand(self) -> None:
        # set up a fake step to receive updates
        st = FakeStep()

        # patch runprocess to handle the 'echo', below
        self.patch_runprocess(
            Expect(['echo', 'hello'], os.path.join(self.basedir, 'wfb', 'workdir'))
            .update('header', 'headers')
            .update('stdout', 'hello\n')
            .update('rc', 0)
            .exit(0)
        )

        await self.wfb.callRemote(
            "startCommand",
            FakeRemote(st),
            "13",
            "shell",
            {"command": ['echo', 'hello'], "workdir": 'workdir'},
        )
        await st.wait_for_finish()
        self.assertEqual(
            st.actions,
            [
                ['update', [[{'stdout': 'hello\n'}, 0]]],
                ['update', [[{'rc': 0}, 0]]],
                ['update', [[{'elapsed': 1}, 0]]],
                ['update', [[{'header': 'headers\n'}, 0]]],
                ['complete', None],
            ],
        )

    def disable_gc(self) -> None:
        # The master keeps an object for as long as the worker has a reference to it, so the
        # references must go away without the help of the garbage collector.
        gc.collect()
        if gc.isenabled():
            gc.disable()
            self.addCleanup(gc.enable)

    @async_to_deferred
    async def check_references_released(
        self, command: str, args: dict[str, Any], remote_arg: str | None = None
    ) -> None:
        self.disable_gc()

        st = FakeStep()
        disconnect_callbacks: list[Any] = []
        command_ref = FakeRemoteCommand(st, disconnect_callbacks)
        refs: list[weakref.ref[FakeRemote]] = [weakref.ref(command_ref)]
        if remote_arg is not None:
            master_file = FakeRemote(FakeMasterFile())
            refs.append(weakref.ref(master_file))
            args[remote_arg] = master_file
            del master_file

        d = self.wfb.callRemote("startCommand", command_ref, "13", command, args)
        del command_ref, args
        await d
        await st.wait_for_finish()
        # let the callbacks that finish the command return
        await task.deferLater(cast("IReactorTime", reactor), 0, lambda: None)

        self.assertEqual(st.actions[-1], ['complete', None])
        self.assertEqual(disconnect_callbacks, [])
        self.assertEqual([ref() for ref in refs], [None] * len(refs))

    def test_references_released_shell(self) -> defer.Deferred[None]:
        self.patch_runprocess(
            Expect(['echo', 'hello'], os.path.join(self.basedir, 'wfb', 'workdir'))
            .update('rc', 0)
            .exit(0)
        )
        return self.check_references_released(
            "shell", {"command": ['echo', 'hello'], "workdir": 'workdir'}
        )

    def test_references_released_upload_file(self) -> defer.Deferred[None]:
        os.makedirs(os.path.join(self.basedir, 'wfb'), exist_ok=True)
        with open(os.path.join(self.basedir, 'wfb', 'data'), 'w') as f:
            f.write('data')
        return self.check_references_released(
            "uploadFile",
            {"workdir": '.', "workersrc": 'data', "maxsize": None, "blocksize": 64},
            remote_arg='writer',
        )

    def test_references_released_upload_directory(self) -> defer.Deferred[None]:
        os.makedirs(os.path.join(self.basedir, 'wfb', 'dir'))
        return self.check_references_released(
            "uploadDirectory",
            {
                "workdir": '.',
                "workersrc": 'dir',
                "maxsize": None,
                "blocksize": 64,
                "compress": None,
            },
            remote_arg='writer',
        )

    def test_references_released_download_file(self) -> defer.Deferred[None]:
        return self.check_references_released(
            "downloadFile",
            {
                "workdir": '.',
                "workerdest": 'data',
                "maxsize": None,
                "blocksize": 64,
                "mode": None,
            },
            remote_arg='reader',
        )

    @async_to_deferred
    async def test_references_released_builder_removed(self) -> None:
        self.patch_runprocess(
            Expect(['sleep', '10'], os.path.join(self.basedir, 'wfb', 'workdir'))
            .update('header', 'headers\n')
            .update('wait', True)
        )

        self.disable_gc()

        st = FakeStep()
        disconnect_callbacks: list[Any] = []
        command_ref = FakeRemoteCommand(st, disconnect_callbacks)
        ref = weakref.ref(command_ref)
        await self.wfb.callRemote(
            "startCommand",
            command_ref,
            "13",
            "shell",
            {"command": ['sleep', '10'], "workdir": 'workdir'},
        )
        del command_ref
        self.assertEqual(len(disconnect_callbacks), 1)

        # this is what the bot does when the master removes the builder
        await defer.maybeDeferred(self.bot.builders['wfb'].disownServiceParent)
        await task.deferLater(cast("IReactorTime", reactor), 0, lambda: None)

        self.assertEqual(disconnect_callbacks, [])
        self.assertIsNone(ref())
        self.assertEqual(st.actions, [['update', [[{'header': 'headers\n'}, 0]]]])

    @async_to_deferred
    async def test_startCommand_interruptCommand(self) -> None:
        # set up a fake step to receive updates
        st = FakeStep()

        # patch runprocess to pretend to sleep (it will really just hang forever,
        # except that we interrupt it)
        self.patch_runprocess(
            Expect(['sleep', '10'], os.path.join(self.basedir, 'wfb', 'workdir'))
            .update('header', 'headers')
            .update('wait', True)
        )

        await self.wfb.callRemote(
            "startCommand",
            FakeRemote(st),
            "13",
            "shell",
            {"command": ['sleep', '10'], "workdir": 'workdir'},
        )

        # wait a jiffy..
        d: defer.Deferred[None] = defer.Deferred()
        cast("IReactorTime", reactor).callLater(0.01, d.callback, None)
        await d

        # and then interrupt the step
        await self.wfb.callRemote("interruptCommand", "13", "tl/dr")

        await st.wait_for_finish()

        self.assertEqual(
            st.actions,
            [
                ['update', [[{'rc': -1}, 0]]],
                ['update', [[{'header': 'headerskilling\n'}, 0]]],
                ['complete', None],
            ],
        )

    @async_to_deferred
    async def test_startCommand_failure(self) -> None:
        # set up a fake step to receive updates
        st = FakeStep()

        # patch runprocess to generate a failure
        self.patch_runprocess(
            Expect(['sleep', '10'], os.path.join(self.basedir, 'wfb', 'workdir')).exception(
                failure.Failure(Exception("Oops"))
            )
        )
        # patch the log.err, otherwise trial will think something *actually*
        # failed
        self.patch(log, "err", lambda f: None)

        await self.wfb.callRemote(
            "startCommand",
            FakeRemote(st),
            "13",
            "shell",
            {"command": ['sleep', '10'], "workdir": 'workdir'},
        )

        await st.wait_for_finish()

        self.assertEqual(st.actions[1][0], 'complete')
        self.assertTrue(isinstance(st.actions[1][1], failure.Failure))

    @async_to_deferred
    async def test_startCommand_missing_args(self) -> None:
        # set up a fake step to receive updates
        st = FakeStep()

        def do_start() -> defer.Deferred[Any]:
            return self.wfb.callRemote("startCommand", FakeRemote(st), "13", "shell", {})

        with self.assertRaises(KeyError):
            await do_start()

    @async_to_deferred
    async def test_startCommand_invalid_command(self) -> None:
        # set up a fake step to receive updates
        st = FakeStep()

        def do_start() -> defer.Deferred[Any]:
            return self.wfb.callRemote("startCommand", FakeRemote(st), "13", "invalid command", {})

        with self.assertRaises(base.UnknownCommand) as e:
            await do_start()
        self.assertEqual(
            e.exception.args,
            ("(command 13): unrecognized WorkerCommand 'invalid command'",),
        )


class TestBotFactory(unittest.TestCase):
    def setUp(self) -> None:
        self.bf = pb.BotFactory('mstr', 9010, 35, 200)

    # tests

    def test_timers(self) -> None:
        clock = self.bf._reactor = task.Clock()

        calls = []

        def callRemote(method: str) -> defer.Deferred[None]:
            calls.append(clock.seconds())
            self.assertEqual(method, 'keepalive')
            # simulate the response taking a few seconds
            d: defer.Deferred[None] = defer.Deferred()
            clock.callLater(5, d.callback, None)
            return d

        self.bf.perspective = mock.Mock()
        self.bf.perspective.callRemote = callRemote

        self.bf.startTimers()
        clock.callLater(100, self.bf.stopTimers)

        clock.pump(1 for _ in range(150))
        self.assertEqual(calls, [35, 70])

    def test_timers_exception(self) -> None:
        clock = self.bf._reactor = task.Clock()

        self.bf.perspective = mock.Mock()

        def callRemote(method: str) -> defer.Deferred[None]:
            return defer.fail(RuntimeError("oh noes"))

        self.bf.perspective.callRemote = callRemote

        self.bf.startTimers()
        clock.advance(35)
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)


# note that the Worker class is tested in test_bot_Worker
