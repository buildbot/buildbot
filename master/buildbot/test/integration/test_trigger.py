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

from io import StringIO
from typing import TYPE_CHECKING

from twisted.internet import defer

from buildbot.test.util.integration import RunMasterBase
from buildbot.test.util.integration import print_build

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType

# This integration test creates a master and worker environment,
# with two builders and a trigger step linking them

expectedOutputRegex = r"""\*\*\* BUILD 1 \*\*\* ==> build successful \(success\)
    \*\*\* STEP worker_preparation \*\*\* ==> worker local1 ready \(success\)
    \*\*\* STEP shell \*\*\* ==> 'echo hello' \(success\)
        log:stdio \({loglines}\)
    \*\*\* STEP trigger \*\*\* ==> triggered trigsched, 1 success \(success\)
       url:trigsched #2 \(http://localhost:8080/#/buildrequests/2\)
       url:success: build #1 \(http://localhost:8080/#/builders/(1|2)/builds/1\)
    \*\*\* STEP shell_1 \*\*\* ==> 'echo world' \(success\)
        log:stdio \({loglines}\)
\*\*\* BUILD 2 \*\*\* ==> build successful \(success\)
    \*\*\* STEP worker_preparation \*\*\* ==> worker local1 ready \(success\)
    \*\*\* STEP shell \*\*\* ==> 'echo ola' \(success\)
        log:stdio \({loglines}\)
"""


class TriggeringMaster(RunMasterBase):
    change = {
        "branch": "master",
        "files": ["foo.c"],
        "author": "me@foo.com",
        "committer": "me@foo.com",
        "comments": "good stuff",
        "revision": "HEAD",
        "project": "none",
    }

    @defer.inlineCallbacks
    def setup_config(self, addFailure: bool = False) -> InlineCallbacksType[None]:
        c = {}
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.plugins import steps  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415

        c['schedulers'] = [
            schedulers.Triggerable(name="trigsched", builderNames=["build"]),
            schedulers.AnyBranchScheduler(name="sched", builderNames=["testy"]),
        ]

        f = BuildFactory()
        f.addStep(steps.ShellCommand(command='echo hello'))
        f.addStep(
            steps.Trigger(schedulerNames=['trigsched'], waitForFinish=True, updateSourceStamp=True)
        )
        f.addStep(steps.ShellCommand(command='echo world'))
        f2 = BuildFactory()
        f2.addStep(steps.ShellCommand(command='echo ola'))
        c['builders'] = [
            BuilderConfig(name="testy", workernames=["local1"], factory=f),
            BuilderConfig(name="build", workernames=["local1"], factory=f2),
        ]
        if addFailure:
            f3 = BuildFactory()
            f3.addStep(steps.ShellCommand(command='false'))
            c['builders'].append(BuilderConfig(name="build2", workernames=["local1"], factory=f3))
            c['builders'].append(BuilderConfig(name="build3", workernames=["local1"], factory=f2))
            c['schedulers'][0] = schedulers.Triggerable(
                name="trigsched", builderNames=["build", "build2", "build3"]
            )
        yield self.setup_master(c)

    @defer.inlineCallbacks
    def test_trigger(self) -> InlineCallbacksType[None]:
        yield self.setup_config()

        build = yield self.doForceBuild(wantSteps=True, useChange=self.change, wantLogs=True)

        self.assertEqual(build['steps'][2]['state_string'], 'triggered trigsched, 1 success')
        builds = yield self.master.data.get(("builds",))
        self.assertEqual(len(builds), 2)
        dump = StringIO()
        for b in builds:
            yield print_build(b, self.master, dump)
        # depending on the environment the number of lines is different between
        # test hosts
        loglines = builds[1]['steps'][1]['logs'][0]['num_lines']
        self.assertRegex(dump.getvalue(), expectedOutputRegex.format(loglines=loglines))

    @defer.inlineCallbacks
    def test_trigger_failure(self) -> InlineCallbacksType[None]:
        yield self.setup_config(addFailure=True)

        build = yield self.doForceBuild(wantSteps=True, useChange=self.change, wantLogs=True)

        self.assertEqual(
            build['steps'][2]['state_string'], 'triggered trigsched, 2 successes, 1 failure'
        )
        builds = yield self.master.data.get(("builds",))
        self.assertEqual(len(builds), 4)

    @defer.inlineCallbacks
    def test_trigger_wait_for_worker_timeout(self) -> InlineCallbacksType[None]:
        from buildbot.config import BuilderConfig  # noqa: PLC0415
        from buildbot.plugins import schedulers  # noqa: PLC0415
        from buildbot.plugins import steps  # noqa: PLC0415
        from buildbot.process.factory import BuildFactory  # noqa: PLC0415
        from buildbot.process.results import CANCELLED  # noqa: PLC0415
        from buildbot.process.results import FAILURE  # noqa: PLC0415

        f_parent = BuildFactory()
        f_parent.addStep(
            steps.Trigger(
                schedulerNames=['trigsched'],
                waitForFinish=True,
                waitForWorkerTimeout=0.5,
                haltOnFailure=True,
            )
        )
        f_child = BuildFactory()
        f_child.addStep(steps.ShellCommand(command='echo unreachable'))

        c = {
            'schedulers': [
                schedulers.Triggerable(name="trigsched", builderNames=["offline_child"]),
                schedulers.AnyBranchScheduler(name="sched", builderNames=["testy"]),
            ],
            'builders': [
                BuilderConfig(name="testy", workernames=["local1"], factory=f_parent),
                BuilderConfig(
                    name="offline_child",
                    workernames=["local1"],
                    factory=f_child,
                    canStartBuild=lambda *_: False,
                ),
            ],
        }
        yield self.setup_master(c)

        build = yield self.doForceBuild(wantSteps=True, useChange=self.change, wantLogs=True)
        self.assertEqual(build['results'], FAILURE)
        self.assertEqual(build['steps'][1]['results'], FAILURE)

        buildrequests = yield self.master.data.get(("buildrequests",))
        child_brs = [br for br in buildrequests if br['builderid'] != build['builderid']]
        self.assertEqual(len(child_brs), 1)
        self.assertTrue(child_brs[0]['complete'])
        self.assertEqual(child_brs[0]['results'], CANCELLED)
