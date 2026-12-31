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

from twisted.internet import defer
from twisted.internet import reactor
from twisted.python import log
from twisted.python.filepath import FilePath

from buildbot import util
from buildbot.clients import tryclient
from buildbot.schedulers import trysched
from buildbot.test.util import www
from buildbot.test.util.integration import RunMasterBase

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Sequence

    from twisted.internet import protocol


# wait for some asynchronous result
async def waitFor(fn: Callable[[], bool | None]) -> bool:
    while True:
        res = fn()
        if res:
            return res
        await util.asyncSleep(0.01)


class Schedulers(RunMasterBase, www.RequiresWwwMixin):
    def setUp(self) -> None:
        self.master = None  # type: ignore[assignment]
        self.sch: trysched.TryBase | None = None

        def spawnProcess(
            pp: protocol.ProcessProtocol,
            executable: str,
            args: Sequence[str],
            environ: dict[str, str],
        ) -> None:
            tmpfile = os.path.join(self.jobdir, 'tmp', 'testy')
            newfile = os.path.join(self.jobdir, 'new', 'testy')
            with open(tmpfile, "w", encoding='utf-8') as f:
                f.write(pp.job)  # type: ignore[attr-defined]
            os.rename(tmpfile, newfile)
            log.msg(f"wrote jobfile {newfile}")
            # get the scheduler to poll this directory now
            d = self.sch.watcher.poll()  # type: ignore[union-attr]
            d.addErrback(log.err, 'while polling')

            @d.addCallback
            def finished(_: object) -> None:
                st = mock.Mock()
                st.value.signal = None
                st.value.exitCode = 0
                pp.processEnded(st)

        self.patch(reactor, 'spawnProcess', spawnProcess)

        self.sourcestamp = tryclient.SourceStamp(branch='br', revision='rr', patch=(0, '++--'))

        def getSourceStamp(
            vctype: str, treetop: str, branch: str | None = None, repository: str | None = None
        ) -> defer.Deferred[tryclient.SourceStamp]:
            return defer.succeed(self.sourcestamp)

        self.patch(tryclient, 'getSourceStamp', getSourceStamp)

        self.output: list[str] = []

        # stub out printStatus, as it's timing-based and thus causes
        # occasional test failures.
        self.patch(tryclient.Try, 'printStatus', lambda _: None)

        def output(*msg: object) -> None:
            msg = ' '.join(map(str, msg))  # type: ignore[assignment]
            log.msg(f"output: {msg}")
            self.output.append(msg)  # type: ignore[arg-type]

        self.patch(tryclient, 'output', output)

    def setupJobdir(self) -> str:
        jobdir = FilePath(self.mktemp())
        jobdir.createDirectory()
        self.jobdir = jobdir.path
        for sub in 'new', 'tmp', 'cur':
            jobdir.child(sub).createDirectory()
        return self.jobdir

    async def setup_config(self, extra_config: dict[str, Any]) -> None:
        c: dict[str, Any] = {}
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.process import results  # noqa: PLC0415
        from buildbot.process.buildstep import BuildStep  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415

        class MyBuildStep(BuildStep):
            def run(self) -> int:  # type: ignore[override]
                return results.SUCCESS

        c['change_source'] = []
        c['schedulers'] = []  # filled in above
        f1 = BuildFactory()
        f1.addStep(MyBuildStep(name='one'))
        f1.addStep(MyBuildStep(name='two'))
        c['builders'] = [
            BuilderConfig(name="a", workernames=["local1"], factory=f1),
        ]
        c['title'] = "test"
        c['titleURL'] = "test"
        c['buildbotURL'] = "http://localhost:8010/"
        c['mq'] = {'debug': True}
        # test wants to influence the config, but we still return a new config
        # each time
        c.update(extra_config)
        await self.setup_master(c)

    async def startMaster(self, sch: trysched.TryBase) -> None:
        extra_config = {
            'schedulers': [sch],
        }
        self.sch = sch

        await self.setup_config(extra_config)

        # wait until the scheduler is active
        await waitFor(lambda: self.sch.active)  # type: ignore[union-attr]

        # and, for Try_Userpass, until it's registered its port
        if isinstance(self.sch, trysched.Try_Userpass):

            def getSchedulerPort() -> bool | None:
                if not self.sch.registrations:  # type: ignore[union-attr]
                    return None
                self.serverPort = self.sch.registrations[0].getPort()  # type: ignore[union-attr]
                log.msg(f"Scheduler registered at port {self.serverPort}")
                return True

            await waitFor(getSchedulerPort)

    def runClient(self, config: dict[str, Any]) -> defer.Deferred[Any]:
        self.clt = tryclient.Try(config)
        return self.clt.run_impl()

    async def test_userpass_no_wait(self) -> None:
        await self.startMaster(
            trysched.Try_Userpass(name='try', builderNames=['a'], port=0, userpass=[('u', b'p')])  # type: ignore[arg-type, list-item]
        )
        await self.runClient({
            'connect': 'pb',
            'master': f'127.0.0.1:{self.serverPort}',
            'username': 'u',
            'passwd': b'p',
        })
        self.assertEqual(
            self.output,
            [
                "using 'pb' connect method",
                'job created',
                'Delivering job; comment= None',
                'job has been delivered',
                'not waiting for builds to finish',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 1)

    async def test_userpass_wait(self) -> None:
        await self.startMaster(
            trysched.Try_Userpass(name='try', builderNames=['a'], port=0, userpass=[('u', b'p')])  # type: ignore[arg-type, list-item]
        )
        await self.runClient({
            'connect': 'pb',
            'master': f'127.0.0.1:{self.serverPort}',
            'username': 'u',
            'passwd': b'p',
            'wait': True,
        })
        self.assertEqual(
            self.output,
            [
                "using 'pb' connect method",
                'job created',
                'Delivering job; comment= None',
                'job has been delivered',
                'All Builds Complete',
                'a: success (build successful)',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 1)

    async def test_userpass_wait_bytes(self) -> None:
        self.sourcestamp = tryclient.SourceStamp(branch=b'br', revision=b'rr', patch=(0, b'++--'))  # type: ignore[arg-type]

        await self.startMaster(
            trysched.Try_Userpass(name='try', builderNames=['a'], port=0, userpass=[('u', b'p')])  # type: ignore[arg-type, list-item]
        )
        await self.runClient({
            'connect': 'pb',
            'master': f'127.0.0.1:{self.serverPort}',
            'username': 'u',
            'passwd': b'p',
            'wait': True,
        })
        self.assertEqual(
            self.output,
            [
                "using 'pb' connect method",
                'job created',
                'Delivering job; comment= None',
                'job has been delivered',
                'All Builds Complete',
                'a: success (build successful)',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 1)

    async def test_userpass_wait_dryrun(self) -> None:
        await self.startMaster(
            trysched.Try_Userpass(name='try', builderNames=['a'], port=0, userpass=[('u', b'p')])  # type: ignore[arg-type, list-item]
        )
        await self.runClient({
            'connect': 'pb',
            'master': f'127.0.0.1:{self.serverPort}',
            'username': 'u',
            'passwd': b'p',
            'wait': True,
            'dryrun': True,
        })
        self.assertEqual(
            self.output,
            [
                "using 'pb' connect method",
                'job created',
                'Job:\n'
                '\tRepository: \n'
                '\tProject: \n'
                '\tBranch: br\n'
                '\tRevision: rr\n'
                '\tBuilders: None\n'
                '++--',
                'job has been delivered',
                'All Builds Complete',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 0)

    async def test_userpass_list_builders(self) -> None:
        await self.startMaster(
            trysched.Try_Userpass(name='try', builderNames=['a'], port=0, userpass=[('u', b'p')])  # type: ignore[arg-type, list-item]
        )
        await self.runClient({
            'connect': 'pb',
            'get-builder-names': True,
            'master': f'127.0.0.1:{self.serverPort}',
            'username': 'u',
            'passwd': b'p',
        })
        self.assertEqual(
            self.output,
            [
                "using 'pb' connect method",
                'The following builders are available for the try scheduler: ',
                'a',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 0)

    async def test_jobdir_no_wait(self) -> None:
        jobdir = self.setupJobdir()
        await self.startMaster(trysched.Try_Jobdir(name='try', builderNames=['a'], jobdir=jobdir))
        await self.runClient({
            'connect': 'ssh',
            'master': '127.0.0.1',
            'username': 'u',
            'passwd': b'p',
            'builders': 'a',  # appears to be required for ssh
        })
        self.assertEqual(
            self.output,
            [
                "using 'ssh' connect method",
                'job created',
                'job has been delivered',
                'not waiting for builds to finish',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 1)

    async def test_jobdir_wait(self) -> None:
        jobdir = self.setupJobdir()
        await self.startMaster(trysched.Try_Jobdir(name='try', builderNames=['a'], jobdir=jobdir))
        await self.runClient({
            'connect': 'ssh',
            'wait': True,
            'host': '127.0.0.1',
            'username': 'u',
            'passwd': b'p',
            'builders': 'a',  # appears to be required for ssh
        })
        self.assertEqual(
            self.output,
            [
                "using 'ssh' connect method",
                'job created',
                'job has been delivered',
                'waiting for builds with ssh is not supported',
            ],
        )
        buildsets = await self.master.db.buildsets.getBuildsets()
        self.assertEqual(len(buildsets), 1)
