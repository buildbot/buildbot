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

from buildbot.process.buildstep import BuildStep
from buildbot.process.results import FAILURE
from buildbot.process.results import SUCCESS
from buildbot.steps.transfer import DirectoryUpload
from buildbot.steps.transfer import FileDownload
from buildbot.steps.transfer import FileUpload
from buildbot.steps.transfer import MultipleFileUpload
from buildbot.steps.transfer import StringDownload
from buildbot.steps.worker import CompositeStepMixin
from buildbot.test.util.decorators import flaky
from buildbot.test.util.integration import RunMasterBase
from buildbot.util.twisted import async_to_deferred

# This integration test creates a master and worker environment
# and make sure the transfer steps are working

# When new protocols are added, make sure you update this test to exercise
# your proto implementation


class TransferStepsMasterPb(RunMasterBase):
    proto = "pb"

    async def setup_config(self, bigfilename: str) -> None:
        c = {}
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415

        c['schedulers'] = [schedulers.ForceScheduler(name="force", builderNames=["testy"])]

        f = BuildFactory()
        # do a bunch of transfer to exercise the protocol
        f.addStep(StringDownload("filecontent", workerdest="dir/file1.txt"))
        f.addStep(StringDownload("filecontent2", workerdest="dir/file2.txt"))
        # create 8 MB file
        with open(bigfilename, 'w', encoding='utf-8') as o:
            buf = "xxxxxxxx" * 1024
            for _ in range(1000):
                o.write(buf)
        f.addStep(FileDownload(mastersrc=bigfilename, workerdest="bigfile.txt"))
        f.addStep(FileUpload(workersrc="dir/file2.txt", masterdest="master.txt"))
        f.addStep(FileDownload(mastersrc="master.txt", workerdest="dir/file3.txt"))
        f.addStep(DirectoryUpload(workersrc="dir", masterdest="dir"))
        c['builders'] = [BuilderConfig(name="testy", workernames=["local1"], factory=f)]
        await self.setup_master(c)

    async def setup_config_glob(self) -> None:
        c = {}
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415

        class CustomStep(BuildStep, CompositeStepMixin):
            @async_to_deferred
            async def run(self) -> int:
                content = await self.getFileContentFromWorker(
                    "dir/file1.txt", abandonOnFailure=True
                )
                assert content == "filecontent"
                return SUCCESS

        c['schedulers'] = [schedulers.ForceScheduler(name="force", builderNames=["testy"])]

        f = BuildFactory()
        f.addStep(StringDownload("filecontent", workerdest="dir/file1.txt"))
        f.addStep(StringDownload("filecontent2", workerdest="dir/notafile1.txt"))
        f.addStep(StringDownload("filecontent2", workerdest="dir/only1.txt"))
        f.addStep(
            MultipleFileUpload(
                workersrcs=["dir/file*.txt", "dir/not*.txt", "dir/only?.txt"],
                masterdest="dest/",
                glob=True,
            )
        )
        f.addStep(CustomStep())
        c['builders'] = [BuilderConfig(name="testy", workernames=["local1"], factory=f)]
        await self.setup_master(c)

    async def setup_config_single_step(self, step: BuildStep) -> None:
        c = {}
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415

        c['schedulers'] = [schedulers.ForceScheduler(name="force", builderNames=["testy"])]

        f = BuildFactory()

        f.addStep(step)
        c['builders'] = [BuilderConfig(name="testy", workernames=["local1"], factory=f)]
        await self.setup_master(c)

    def readMasterDirContents(self, top: str) -> dict[str, str]:
        contents = {}
        for root, _, files in os.walk(top):
            for name in files:
                fn = os.path.join(root, name)
                with open(fn, encoding='utf-8') as f:
                    contents[fn] = f.read()
        return contents

    @flaky(bugNumber=4407, onPlatform='win32')
    async def test_transfer(self) -> None:
        await self.setup_config(bigfilename=self.mktemp())

        build = await self.doForceBuild(wantSteps=True, wantLogs=True)
        self.assertEqual(build['results'], SUCCESS)
        dirContents = self.readMasterDirContents("dir")
        self.assertEqual(
            dirContents,
            {
                os.path.join('dir', 'file1.txt'): 'filecontent',
                os.path.join('dir', 'file2.txt'): 'filecontent2',
                os.path.join('dir', 'file3.txt'): 'filecontent2',
            },
        )

        # cleanup our mess (worker is cleaned up by parent class)
        shutil.rmtree("dir")
        os.unlink("master.txt")

    async def test_globTransfer(self) -> None:
        await self.setup_config_glob()
        build = await self.doForceBuild(wantSteps=True, wantLogs=True)
        self.assertEqual(build['results'], SUCCESS)
        dirContents = self.readMasterDirContents("dest")
        self.assertEqual(
            dirContents,
            {
                os.path.join('dest', 'file1.txt'): 'filecontent',
                os.path.join('dest', 'notafile1.txt'): 'filecontent2',
                os.path.join('dest', 'only1.txt'): 'filecontent2',
            },
        )

        # cleanup
        shutil.rmtree("dest")

    async def test_no_exist_file_upload(self) -> None:
        step = FileUpload(workersrc="dir/noexist_path", masterdest="master_dest")
        await self.setup_config_single_step(step)

        build = await self.doForceBuild(wantSteps=True, wantLogs=True)
        self.assertEqual(build['results'], FAILURE)
        res = await self.checkBuildStepLogExist(build, "Cannot open file")
        self.assertTrue(res)
        self.assertFalse(os.path.exists("master_dest"))

    async def test_no_exist_directory_upload(self) -> None:
        step = DirectoryUpload(workersrc="dir/noexist_path", masterdest="master_dest")
        await self.setup_config_single_step(step)

        build = await self.doForceBuild(wantSteps=True, wantLogs=True)
        self.assertEqual(build['results'], FAILURE)
        res = await self.checkBuildStepLogExist(build, "Cannot read directory")
        self.assertTrue(res)
        self.assertFalse(os.path.exists("master_dest"))

    async def test_no_exist_multiple_file_upload(self) -> None:
        step = MultipleFileUpload(workersrcs=["dir/noexist_path"], masterdest="master_dest")
        await self.setup_config_single_step(step)

        build = await self.doForceBuild(wantSteps=True, wantLogs=True)
        self.assertEqual(build['results'], FAILURE)
        res = await self.checkBuildStepLogExist(build, "not available at worker")
        self.assertTrue(res)
        self.assertEqual(self.readMasterDirContents("master_dest"), {})


class TransferStepsMasterNull(TransferStepsMasterPb):
    proto = "null"


class TransferStepsMasterMsgPack(TransferStepsMasterPb):
    proto = "msgpack"
