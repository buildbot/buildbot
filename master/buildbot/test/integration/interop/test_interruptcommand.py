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

from buildbot.process.results import CANCELLED
from buildbot.test.util.decorators import flaky
from buildbot.test.util.integration import RunMasterBase
from buildbot.util import asyncSleep
from buildbot.util.twisted import async_to_deferred


class InterruptCommand(RunMasterBase):
    """Make sure we can interrupt a command"""

    async def setup_config(self) -> None:
        c = {}
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.plugins import steps  # noqa: PLC0415
        from buildbot.plugins import util  # noqa: PLC0415

        class SleepAndInterrupt(steps.ShellSequence):  # type: ignore[name-defined]
            @async_to_deferred
            async def run(self) -> None:
                if self.worker.worker_system == "nt":
                    sleep = "waitfor SomethingThatIsNeverHappening /t 100 >nul 2>&1"
                else:
                    sleep = ["sleep", "100"]  # type: ignore[assignment]
                d = self.runShellSequence([util.ShellArg(sleep)])
                await asyncSleep(1)
                self.interrupt("just testing")
                res = await d
                return res

        c['schedulers'] = [schedulers.ForceScheduler(name="force", builderNames=["testy"])]

        f = util.BuildFactory()
        f.addStep(SleepAndInterrupt())
        c['builders'] = [util.BuilderConfig(name="testy", workernames=["local1"], factory=f)]

        await self.setup_master(c)

    @flaky(bugNumber=4404, onPlatform='win32')
    async def test_interrupt(self) -> None:
        await self.setup_config()
        build = await self.doForceBuild(wantSteps=True)
        self.assertEqual(build['steps'][-1]['results'], CANCELLED)


class InterruptCommandPb(InterruptCommand):
    proto = "pb"


class InterruptCommandMsgPack(InterruptCommand):
    proto = "msgpack"
