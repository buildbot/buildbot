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

from typing import Any

from packaging.version import parse as parse_version
from twisted.trial import unittest

from buildbot import config
from buildbot import interfaces
from buildbot.process.properties import Interpolate
from buildbot.process.properties import Properties
from buildbot.process.properties import Property
from buildbot.test.fake import docker
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.worker import docker as dockerworker


class TestDockerLatentWorker(ConfigErrorsMixin, TestReactorMixin, unittest.TestCase):
    _client: docker.Client

    async def setupWorker(self, *args: Any, **kwargs: Any) -> dockerworker.DockerLatentWorker:
        worker = dockerworker.DockerLatentWorker(*args, **kwargs)
        master = await fakemaster.make_master(self, wantData=True)
        fakemaster.master = master  # type: ignore[attr-defined]
        worker.setServiceParent(master)
        await master.startService()
        self.addCleanup(master.stopService)
        return worker

    def _create_client(self, *args: Any, **kwargs: Any) -> docker.Client:
        if self._client is None:
            self._client = docker.Client(*args, **kwargs)
        return self._client

    def setUp(self) -> None:
        self.setup_test_reactor()

        self.patch(dockerworker, 'docker', docker)

        # Patch factory function so that single test uses single client instance.
        self.patch(docker, "APIClient", self._create_client)

        self._client = None  # type: ignore[assignment]

        self.build = Properties(image='busybox:latest', builder='docker_worker', distro='wheezy')
        self.build2 = Properties(image='busybox:latest', builder='docker_worker2', distro='wheezy')
        docker.Client.containerCreated = False
        docker.Client.start_exception = None

    async def test_constructor_noimage_nodockerfile(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            await self.setupWorker('bot', 'pass', 'http://localhost:2375')

    async def test_constructor_noimage_dockerfile(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'http://localhost:2375', dockerfile="FROM ubuntu"
        )
        self.assertEqual(bs.dockerfile, "FROM ubuntu")
        self.assertEqual(bs.image, None)

    async def test_constructor_image_nodockerfile(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'http://localhost:2375', image="myworker")
        self.assertEqual(bs.dockerfile, None)
        self.assertEqual(bs.image, 'myworker')

    async def test_constructor_minimal(self) -> None:
        # Minimal set of parameters
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        self.assertEqual(bs.workername, 'bot')
        self.assertEqual(bs.password, 'pass')
        self.assertEqual(bs.docker_host, 'tcp://1234:2375')
        self.assertEqual(bs.client_args, {})
        self.assertEqual(bs.image, 'worker')
        self.assertEqual(bs.command, [])

    async def test_builds_may_be_incompatible(self) -> None:
        # Minimal set of parameters
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        self.assertEqual(bs.builds_may_be_incompatible, True)

    async def test_contruction_too_old_docker(self) -> None:
        self.patch(dockerworker, 'docker_py_version', parse_version("3.2"))
        with self.assertRaisesConfigError("The python module 'docker>=4.0'"):
            await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')

    async def test_contruction_minimal_docker(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        await bs.start_instance(self.build)
        self.assertEqual(
            [c["Names"] for c in self._client._containers.values()], [["/buildbot-bot-87de7e"]]
        )

    async def test_constructor_nopassword(self) -> None:
        # when no password, it is created automatically
        bs = await self.setupWorker('bot', None, 'tcp://1234:2375', 'worker')
        self.assertEqual(bs.workername, 'bot')
        self.assertEqual(len(bs.password), 20)

    async def test_constructor_all_docker_parameters(self) -> None:
        # Volumes have their own tests
        bs = await self.setupWorker(
            'bot',
            'pass',
            'unix:///var/run/docker.sock',
            'worker_img',
            ['/bin/sh'],
            dockerfile="FROM ubuntu",
            version='1.9',
            tls=True,
            hostconfig={'network_mode': 'fake', 'dns': ['1.1.1.1', '1.2.3.4']},
            custom_context=False,
            buildargs=None,
            encoding='gzip',
        )
        self.assertEqual(bs.workername, 'bot')
        self.assertEqual(bs.docker_host, 'unix:///var/run/docker.sock')
        self.assertEqual(bs.password, 'pass')
        self.assertEqual(bs.image, 'worker_img')
        self.assertEqual(bs.command, ['/bin/sh'])
        self.assertEqual(bs.dockerfile, "FROM ubuntu")
        self.assertEqual(bs.volumes, [])
        self.assertEqual(bs.client_args, {'version': '1.9', 'tls': True})
        self.assertEqual(bs.hostconfig, {'network_mode': 'fake', 'dns': ['1.1.1.1', '1.2.3.4']})
        self.assertFalse(bs.custom_context)
        self.assertEqual(bs.buildargs, None)
        self.assertEqual(bs.encoding, 'gzip')

    async def test_constructor_host_config_build(self) -> None:
        # Volumes have their own tests
        bs = await self.setupWorker(
            'bot',
            'pass',
            'unix:///var/run/docker.sock',
            'worker_img',
            ['/bin/sh'],
            dockerfile="FROM ubuntu",
            volumes=["/tmp:/tmp:ro"],
            hostconfig={'network_mode': 'fake', 'dns': ['1.1.1.1', '1.2.3.4']},
            custom_context=False,
            buildargs=None,
            encoding='gzip',
        )
        await bs.start_instance(self.build)
        expected = {
            'network_mode': 'fake',
            'dns': ['1.1.1.1', '1.2.3.4'],
            'binds': ['/tmp:/tmp:ro'],
            "init": True,
        }
        self.assertEqual(self._client.call_args_create_host_config, [expected])

    async def test_constructor_host_config_build_set_init(self) -> None:
        # Volumes have their own tests
        bs = await self.setupWorker(
            'bot',
            'pass',
            'unix:///var/run/docker.sock',
            'worker_img',
            ['/bin/sh'],
            dockerfile="FROM ubuntu",
            volumes=["/tmp:/tmp:ro"],
            hostconfig={'network_mode': 'fake', 'dns': ['1.1.1.1', '1.2.3.4'], 'init': False},
            custom_context=False,
            buildargs=None,
            encoding='gzip',
        )
        await bs.start_instance(self.build)
        self.assertEqual(
            self._client.call_args_create_host_config,
            [
                {
                    'network_mode': 'fake',
                    'dns': ['1.1.1.1', '1.2.3.4'],
                    'init': False,
                    'binds': ['/tmp:/tmp:ro'],
                }
            ],
        )

    async def test_start_instance_docker_host_renderable(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            docker_host=Interpolate('tcp://value-%(prop:builder)s'),
            image='worker',
        )
        await bs.start_instance(self.build)
        self.assertEqual(self._client.base_url, 'tcp://value-docker_worker')

    async def test_start_instance_volume_renderable(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'worker',
            ['bin/bash'],
            volumes=[
                Interpolate('/data:/worker/%(kw:builder)s/build', builder=Property('builder'))
            ],
        )
        await bs.start_instance(self.build)
        self.assertEqual(len(self._client.call_args_create_container), 1)
        self.assertEqual(
            self._client.call_args_create_container[0]['volumes'], ['/worker/docker_worker/build']
        )

    async def test_start_instance_hostconfig_renderable(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            docker_host='tcp://1234:2375',
            image='worker',
            hostconfig={'prop': Interpolate('value-%(kw:builder)s', builder=Property('builder'))},
        )
        await bs.start_instance(self.build)
        self.assertEqual(len(self._client.call_args_create_container), 1)

        expected = {'prop': 'value-docker_worker', 'binds': [], "init": True}
        self.assertEqual(self._client.call_args_create_host_config, [expected])

    async def test_interpolate_renderables_for_new_build(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'worker',
            ['bin/bash'],
            volumes=[
                Interpolate('/data:/worker/%(kw:builder)s/build', builder=Property('builder'))
            ],
        )
        await bs.start_instance(self.build)
        docker.Client.containerCreated = True
        # the worker recreates the (mock) client on every action, clearing the containers
        # but stop_instance only works if the there is a docker container running
        await bs.stop_instance()
        self.assertTrue(await bs.isCompatibleWithBuild(self.build2))

    async def test_reject_incompatible_build_while_running(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'worker',
            ['bin/bash'],
            volumes=[
                Interpolate('/data:/worker/%(kw:builder)s/build', builder=Property('builder'))
            ],
        )
        await bs.start_instance(self.build)
        self.assertFalse(await bs.isCompatibleWithBuild(self.build2))

    async def test_volume_no_suffix(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'worker',
            ['bin/bash'],
            volumes=['/src/webapp:/opt/webapp'],
        )
        await bs.start_instance(self.build)
        self.assertEqual(len(self._client.call_args_create_container), 1)
        self.assertEqual(len(self._client.call_args_create_host_config), 1)
        self.assertEqual(self._client.call_args_create_container[0]['volumes'], ['/opt/webapp'])
        self.assertEqual(
            self._client.call_args_create_host_config[0]['binds'], ["/src/webapp:/opt/webapp"]
        )

    async def test_volume_ro_rw(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'worker',
            ['bin/bash'],
            volumes=['/src/webapp:/opt/webapp:ro', '~:/backup:rw'],
        )
        await bs.start_instance(self.build)
        self.assertEqual(len(self._client.call_args_create_container), 1)
        self.assertEqual(len(self._client.call_args_create_host_config), 1)
        self.assertEqual(
            self._client.call_args_create_container[0]['volumes'], ['/opt/webapp', '/backup']
        )
        self.assertEqual(
            self._client.call_args_create_host_config[0]['binds'],
            ['/src/webapp:/opt/webapp:ro', '~:/backup:rw'],
        )

    async def test_volume_bad_format(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            await self.setupWorker(
                'bot', 'pass', 'http://localhost:2375', image="worker", volumes=['abcd=efgh']
            )

    async def test_volume_bad_format_renderable(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'http://localhost:2375',
            image="worker",
            volumes=[
                Interpolate('/data==/worker/%(kw:builder)s/build', builder=Property('builder'))
            ],
        )
        with self.assertRaises(config.ConfigErrors):
            await bs.start_instance(self.build)

    async def test_start_instance_image_no_version(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'busybox', ['bin/bash'])
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'busybox')

    async def test_start_instance_image_right_version(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'busybox:latest', ['bin/bash']
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'busybox:latest')

    async def test_start_instance_image_wrong_version(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'busybox:123', ['bin/bash'])
        with self.assertRaises(interfaces.LatentWorkerCannotSubstantiate):
            await bs.start_instance(self.build)

    async def test_start_instance_image_renderable(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', Property('image'), ['bin/bash']
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'busybox:latest')

    async def test_start_instance_noimage_nodockerfile(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'customworker', ['bin/bash'])
        with self.assertRaises(interfaces.LatentWorkerCannotSubstantiate):
            await bs.start_instance(self.build)

    async def test_start_instance_image_and_dockefile(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'customworker', dockerfile='BUG'
        )
        with self.assertRaises(interfaces.LatentWorkerCannotSubstantiate):
            await bs.start_instance(self.build)

    async def test_start_instance_noimage_gooddockerfile(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'customworker', dockerfile='FROM debian:wheezy'
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'customworker')

    async def test_start_instance_noimage_pull(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'alpine:latest', autopull=True
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'alpine:latest')

    async def test_start_instance_image_pull(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'tester:latest', autopull=True
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')
        self.assertEqual(self._client._pullCount, 0)

    async def test_start_instance_image_alwayspull(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'tester:latest', autopull=True, alwaysPull=True
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')
        self.assertEqual(self._client._pullCount, 1)

    async def test_start_instance_image_noauto_alwayspull(self) -> None:
        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'tester:latest', autopull=False, alwaysPull=True
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')
        self.assertEqual(self._client._pullCount, 0)

    async def test_start_instance_noimage_renderabledockerfile(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'customworker',
            dockerfile=Interpolate('FROM debian:%(kw:distro)s', distro=Property('distro')),
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'customworker')

    async def test_start_instance_custom_context_and_buildargs(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'tester:latest',
            dockerfile=Interpolate('FROM debian:latest'),
            custom_context=True,
            buildargs={'sample_arg1': 'test_val1'},
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')

    async def test_start_instance_custom_context_no_buildargs(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'tester:latest',
            dockerfile=Interpolate('FROM debian:latest'),
            custom_context=True,
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')

    async def test_start_instance_buildargs_no_custom_context(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'tcp://1234:2375',
            'tester:latest',
            dockerfile=Interpolate('FROM debian:latest'),
            buildargs={'sample_arg1': 'test_val1'},
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'tester:latest')

    async def test_start_worker_but_already_created_with_same_name(self) -> None:
        bs = await self.setupWorker(
            'existing', 'pass', 'tcp://1234:2375', 'busybox:latest', ['bin/bash']
        )
        _, name = await bs.start_instance(self.build)
        self.assertEqual(name, 'busybox:latest')

    async def test_start_instance_client_start_exception(self) -> None:
        msg = 'The container operating system does not match the host operating system'
        docker.Client.start_exception = docker.errors.APIError(msg)

        bs = await self.setupWorker(
            'bot', 'pass', 'tcp://1234:2375', 'busybox:latest', ['bin/bash']
        )
        with self.assertRaises(interfaces.LatentWorkerCannotSubstantiate):
            await bs.start_instance(self.build)

    async def test_constructor_hostname(self) -> None:
        bs = await self.setupWorker(
            'bot',
            'pass',
            'http://localhost:2375',
            image="myworker_image",
            hostname="myworker_hostname",
        )
        self.assertEqual(bs.hostname, 'myworker_hostname')

    async def test_check_instance_running(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        await bs.start_instance(self.build)
        self.assertEqual(await bs.check_instance(), (True, ""))

    async def test_check_instance_exited(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        await bs.start_instance(self.build)
        for c in self._client._containers.values():
            c["State"] = "exited"

        expected_logs = (
            "logs: \n"
            "log for 8a61192da2b3bb2d922875585e29b74ec0dc4e0117fcbf84c962204e97564cd7\n"
            "1\n"
            "2\n"
            "3\n"
            "end\n"
        )
        self.assertEqual(await bs.check_instance(), (False, expected_logs))

    async def test_stop_instance_stop_NotFound(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        await bs.start_instance(self.build)

        def stop(_: Any, params: Any) -> None:
            raise docker.errors.NotFound

        self.patch(docker.Client, "stop", stop)
        await bs.stop_instance(self.build)  # type: ignore[arg-type]

    async def test_stop_instance_remove_container_NotFound(self) -> None:
        bs = await self.setupWorker('bot', 'pass', 'tcp://1234:2375', 'worker')
        await bs.start_instance(self.build)

        def remove_container(_: Any, params: Any, v: bool = False, force: bool = False) -> None:
            raise docker.errors.NotFound

        self.patch(docker.Client, "remove_container", remove_container)
        await bs.stop_instance(self.build)  # type: ignore[arg-type]


class testDockerPyStreamLogs(unittest.TestCase):
    def compare(self, result: list[str], log: str) -> None:
        self.assertEqual(result, list(dockerworker._handle_stream_line(log)))

    def testEmpty(self) -> None:
        self.compare([], '{"stream":"\\n"}\r\n')

    def testOneLine(self) -> None:
        self.compare([" ---> Using cache"], '{"stream":" ---\\u003e Using cache\\n"}\r\n')

    def testMultipleLines(self) -> None:
        self.compare(
            ["Fetched 8298 kB in 3s (2096 kB/s)", "Reading package lists..."],
            '{"stream": "Fetched 8298 kB in 3s (2096 kB/s)\\nReading package lists..."}\r\n',
        )

    def testError(self) -> None:
        self.compare(
            [
                "ERROR: The command [/bin/sh -c apt-get update && apt-get install -y"
                "    python-dev    python-pip] returned a non-zero code: 127"
            ],
            '{"errorDetail": {"message": "The command [/bin/sh -c apt-get update && '
            'apt-get install -y    python-dev    python-pip] returned a '
            'non-zero code: 127"},'
            ' "error": "The command [/bin/sh -c apt-get update && apt-get install -y'
            '    python-dev    python-pip] returned a non-zero code: 127"}\r\n',
        )
