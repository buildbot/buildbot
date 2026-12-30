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
from typing import Any

from twisted.internet import defer
from twisted.internet import error

from buildbot.config import BuilderConfig
from buildbot.process import buildstep
from buildbot.process import logobserver
from buildbot.process import results
from buildbot.process.factory import BuildFactory
from buildbot.process.project import Project
from buildbot.test.util.integration import RunFakeMasterTestCase
from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from buildbot.process.buildstep import BuildStep


class TestLogObserver(logobserver.LogObserver):
    def __init__(self) -> None:
        self.observed: list[str] = []

    def outReceived(self, data: str) -> None:
        self.observed.append(data)


class Latin1ProducingCustomBuildStep(buildstep.BuildStep):
    @async_to_deferred
    async def run(self) -> int:
        _log = await self.addLog('xx')
        output_str = '\N{CENT SIGN}'
        await _log.addStdout(output_str)  # type: ignore[attr-defined]
        await _log.finish()
        return results.SUCCESS


class BuildStepWithFailingLogObserver(buildstep.BuildStep):
    @async_to_deferred
    async def run(self) -> int:
        self.addLogObserver('xx', logobserver.LineConsumerLogObserver(self.log_consumer))  # type: ignore[arg-type]

        _log = await self.addLog('xx')
        await _log.addStdout('line1\nline2\n')  # type: ignore[attr-defined]
        await _log.finish()

        return results.SUCCESS

    def log_consumer(self) -> None:  # type: ignore[misc]
        _, _ = yield
        raise RuntimeError('fail')


class SucceedingCustomStep(buildstep.BuildStep):
    flunkOnFailure = True

    def run(self) -> defer.Deferred[int]:
        return defer.succeed(results.SUCCESS)


class FailingCustomStep(buildstep.BuildStep):
    flunkOnFailure = True

    def __init__(
        self, exception: type[Exception] = buildstep.BuildStepFailed, *args: Any, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.exception = exception

    @async_to_deferred
    async def run(self) -> None:  # type: ignore[override]
        await defer.succeed(None)
        raise self.exception()


class RunSteps(RunFakeMasterTestCase):
    async def create_config_for_step(
        self, step: BuildStep, builder_kwargs: dict[str, Any] | None = None
    ) -> int:
        config_dict = {
            'builders': [
                BuilderConfig(
                    name="builder",
                    workernames=["worker1"],
                    factory=BuildFactory([step]),
                    **(builder_kwargs or {}),
                ),
            ],
            'workers': [self.createLocalWorker('worker1')],
            'protocols': {'null': {}},
            # Disable checks about missing scheduler.
            'multiMaster': True,
        }

        await self.setup_master(config_dict)
        builder_id = await self.master.data.updates.findBuilderId('builder')
        return builder_id

    async def create_config_for_step_project(self, step: BuildStep) -> int:
        config_dict = {
            'builders': [
                BuilderConfig(
                    name="builder",
                    workernames=["worker1"],
                    factory=BuildFactory([step]),
                    project='project1',
                ),
            ],
            'workers': [self.createLocalWorker('worker1')],
            'projects': [Project(name='project1')],
            'protocols': {'null': {}},
            # Disable checks about missing scheduler.
            'multiMaster': True,
        }

        await self.setup_master(config_dict)
        builder_id = await self.master.data.updates.findBuilderId('builder')
        return builder_id

    async def test_step_raising_buildstepfailed_in_start(self) -> None:
        builder_id = await self.create_config_for_step(FailingCustomStep())

        await self.do_test_build(builder_id)
        await self.assertBuildResults(1, results.FAILURE)

    async def test_step_raising_exception_in_start(self) -> None:
        builder_id = await self.create_config_for_step(FailingCustomStep(exception=ValueError))

        await self.do_test_build(builder_id)
        await self.assertBuildResults(1, results.EXCEPTION)
        self.assertEqual(len(self.flushLoggedErrors(ValueError)), 1)

    async def test_step_raising_connectionlost_in_start(self) -> None:
        """Check whether we can recover from raising ConnectionLost from a step if the worker
        did not actually disconnect
        """
        step = FailingCustomStep(exception=error.ConnectionLost)
        builder_id = await self.create_config_for_step(step)

        await self.do_test_build(builder_id)
        await self.assertBuildResults(1, results.EXCEPTION)

    test_step_raising_connectionlost_in_start.skip = "Results in infinite loop"  # type: ignore[attr-defined]

    async def test_step_raising_in_log_observer(self) -> None:
        step = BuildStepWithFailingLogObserver()
        builder_id = await self.create_config_for_step(step)

        await self.do_test_build(builder_id)
        await self.assertBuildResults(1, results.EXCEPTION)
        await self.assertStepStateString(2, "finished (exception)")
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)

    async def test_Latin1ProducingCustomBuildStep(self) -> None:
        step = Latin1ProducingCustomBuildStep(logEncoding='latin-1')
        builder_id = await self.create_config_for_step(step)

        await self.do_test_build(builder_id)
        await self.assertLogs(
            1,
            {
                'xx': 'o\N{CENT SIGN}\n',
            },
        )

    def _check_and_pop_dynamic_properties(self, properties: dict[str, Any]) -> None:
        for property in ('builddir', 'basedir'):
            self.assertIn(property, properties)
            properties.pop(property)

    async def test_all_properties(self) -> None:
        builder_id = await self.create_config_for_step(SucceedingCustomStep())

        await self.do_test_build(builder_id)

        properties = await self.master.data.get(("builds", 1, "properties"))
        self._check_and_pop_dynamic_properties(properties)

        self.assertEqual(
            properties,
            {
                "buildername": ("builder", "Builder"),
                "builderid": (1, "Builder"),
                "workername": ("worker1", "Worker"),
                "buildnumber": (1, "Build"),
                "branch": (None, "Build"),
                "revision": (None, "Build"),
                "repository": ("", "Build"),
                "codebase": ("", "Build"),
                "project": ("", "Build"),
            },
        )

    async def test_all_properties_project(self) -> None:
        builder_id = await self.create_config_for_step_project(SucceedingCustomStep())

        await self.do_test_build(builder_id)

        properties = await self.master.data.get(('builds', 1, 'properties'))
        self._check_and_pop_dynamic_properties(properties)

        self.assertEqual(
            properties,
            {
                'buildername': ('builder', 'Builder'),
                'builderid': (1, 'Builder'),
                'workername': ('worker1', 'Worker'),
                'buildnumber': (1, 'Build'),
                'branch': (None, 'Build'),
                'projectid': (1, 'Builder'),
                'projectname': ('project1', 'Builder'),
                'revision': (None, 'Build'),
                'repository': ('', 'Build'),
                'codebase': ('', 'Build'),
                'project': ('', 'Build'),
            },
        )

    async def test_build_being_skipped_in_start(self) -> None:
        builder_id = await self.create_config_for_step(
            SucceedingCustomStep(), builder_kwargs={"do_build_if": lambda x: False}
        )

        await self.do_test_build(builder_id)
        await self.assertBuildResults(1, results.SKIPPED)
