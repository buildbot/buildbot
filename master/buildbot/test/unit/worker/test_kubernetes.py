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

import base64
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.interfaces import LatentWorkerFailedToSubstantiate
from buildbot.process.properties import Interpolate
from buildbot.process.properties import Properties
from buildbot.test.fake import fakemaster
from buildbot.test.fake import httpclientservice as fakehttpclientservice
from buildbot.test.fake.fakebuild import FakeBuildForRendering as FakeBuild
from buildbot.test.fake.fakeprotocol import FakeTrivialConnection as FakeBot
from buildbot.test.reactor import TestReactorMixin
from buildbot.util.kubeclientservice import KubeHardcodedConfig
from buildbot.worker import kubernetes

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class FakeResult:
    code = 204


def mock_delete(*args: Any) -> defer.Deferred[FakeResult]:
    return defer.succeed(FakeResult())


KUBE_CTL_PROXY_FAKE = """
import time
import sys

print("Starting to serve on 127.0.0.1:" + sys.argv[2])
sys.stdout.flush()
time.sleep(1000)
"""


KUBE_CTL_PROXY_FAKE_ERROR = """
import time
import sys

print("Issue with the config!", file=sys.stderr)
sys.stderr.flush()
sys.exit(1)
"""


class TestKubernetesWorker(TestReactorMixin, unittest.TestCase):
    worker = None

    def setUp(self) -> None:
        self.setup_test_reactor()

    @defer.inlineCallbacks
    def setupWorker(
        self, *args: Any, config: KubeHardcodedConfig | None = None, **kwargs: Any
    ) -> InlineCallbacksType[kubernetes.KubeLatentWorker]:
        self.patch(kubernetes.KubeLatentWorker, "_generate_random_password", lambda _: "random_pw")

        if config is None:
            config = KubeHardcodedConfig(master_url="https://kube.example.com")

        worker = kubernetes.KubeLatentWorker(
            *args, masterFQDN="buildbot-master", kube_config=config, **kwargs
        )
        self.master = yield fakemaster.make_master(self, wantData=True)
        self._http = yield fakehttpclientservice.HTTPClientService.getService(
            self.master, self, "https://kube.example.com"
        )

        yield worker.setServiceParent(self.master)
        yield self.master.startService()
        self.assertTrue(config.running)
        self.addCleanup(self.master.stopService)
        return worker

    def get_expected_metadata(self) -> dict[str, str]:
        return {"name": "buildbot-worker-87de7e"}

    def get_expected_spec(self, image: str) -> dict[str, Any]:
        return {
            "affinity": {},
            "containers": [
                {
                    "name": "buildbot-worker-87de7e",
                    "image": image,
                    "env": [
                        {"name": "BUILDMASTER", "value": "buildbot-master"},
                        {"name": "BUILDMASTER_PROTOCOL", "value": "pb"},
                        {"name": "WORKERNAME", "value": "worker"},
                        {"name": "WORKERPASS", "value": "random_pw"},
                        {"name": "BUILDMASTER_PORT", "value": "1234"},
                    ],
                    "resources": {},
                    "volumeMounts": [],
                }
            ],
            "nodeSelector": {},
            "restartPolicy": "Never",
            "volumes": [],
        }

    def test_instantiate(self) -> None:
        worker = kubernetes.KubeLatentWorker('worker')
        # class instantiation configures nothing
        self.assertEqual(getattr(worker, '_kube', None), None)

    @defer.inlineCallbacks
    def test_wrong_arg(self) -> InlineCallbacksType[None]:
        with self.assertRaises(TypeError):
            yield self.setupWorker('worker', wrong_param='wrong_param')

    def test_service_arg(self) -> defer.Deferred[kubernetes.KubeLatentWorker]:
        return self.setupWorker('worker')

    @defer.inlineCallbacks
    def test_builds_may_be_incompatible(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')
        # http is lazily created on worker substantiation
        self.assertEqual(worker.builds_may_be_incompatible, True)

    @defer.inlineCallbacks
    def test_start_service(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')
        # http is lazily created on worker substantiation
        self.assertNotEqual(worker._kube, None)

    def expect_pod_delete_nonexisting(self) -> None:
        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            code=404,
            content_json={"message": "Pod not found", "reason": "NotFound"},
        )

    def expect_pod_delete_existing(self, image: str) -> None:
        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            code=200,
            content_json={
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec(image),
            },
        )

    def expect_pod_status_not_found(self) -> None:
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            code=404,
            content_json={"kind": "Status", "reason": "NotFound"},
        )

    def expect_pod_status_exists(self, image: str) -> None:
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            code=200,
            content_json={
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec(image),
            },
        )

    def expect_pod_startup(self, image: str) -> None:
        self._http.expect(
            "post",
            "/api/v1/namespaces/default/pods",
            json={
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec(image),
            },
            code=200,
            content_json={
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec(image),
            },
        )

    def expect_pod_startup_error(self, image: str) -> None:
        self._http.expect(
            "post",
            "/api/v1/namespaces/default/pods",
            json={
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec(image),
            },
            code=400,
            content_json={"kind": "Status", "reason": "MissingName", "message": "need name"},
        )

    @defer.inlineCallbacks
    def test_start_worker(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("rendered:buildbot/buildbot-worker")
        self.expect_pod_delete_existing("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_not_found()

        d = worker.substantiate(None, FakeBuild())
        worker.attached(FakeBot())
        yield d

    def expect_pod_status(self, status: dict[str, Any]) -> None:
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            code=200,
            content_json={
                "kind": "Pod",
                "metadata": self.get_expected_metadata(),
                "spec": self.get_expected_spec("rendered:buildbot/buildbot-worker"),
                "status": status,
            },
        )

    async def assert_check_instance_fails(
        self, worker: kubernetes.KubeLatentWorker, message: str
    ) -> None:
        d = worker.substantiate(None, FakeBuild())  # type: ignore[arg-type]
        self.reactor.advance(10)
        result = await d
        self.assertIsInstance(result, LatentWorkerFailedToSubstantiate)
        self.assertIn(message, str(result))

    def expect_pod_startup_then_status(self, status: dict[str, Any]) -> None:
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("rendered:buildbot/buildbot-worker")
        self.expect_pod_status(status)
        self.expect_pod_delete_existing("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_not_found()

    async def test_start_worker_pod_failed(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_startup_then_status({
            "phase": "Failed",
            "reason": "Evicted",
            "message": "low on memory",
        })
        await self.assert_check_instance_fails(
            worker, "pod buildbot-worker-87de7e is Failed: Evicted low on memory"
        )

    async def test_start_worker_image_pull_backoff(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_startup_then_status({
            "phase": "Pending",
            "containerStatuses": [
                {
                    "name": "buildbot-worker-87de7e",
                    "state": {
                        "waiting": {"reason": "ImagePullBackOff", "message": "no such image"}
                    },
                }
            ],
        })
        await self.assert_check_instance_fails(
            worker, "container buildbot-worker-87de7e is ImagePullBackOff: no such image"
        )

    async def test_start_worker_container_terminated_with_running_service(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_startup_then_status({
            "phase": "Running",
            "containerStatuses": [
                {"name": "db", "state": {"running": {}}},
                {
                    "name": "buildbot-worker-87de7e",
                    "state": {"terminated": {"reason": "Error", "exitCode": 1}},
                },
            ],
        })
        await self.assert_check_instance_fails(
            worker, "container buildbot-worker-87de7e terminated: Error (exit code 1)"
        )

    async def test_start_worker_pod_disappeared(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_not_found()
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        await self.assert_check_instance_fails(worker, "pod buildbot-worker-87de7e not found")

    async def test_start_worker_pending_pod_then_attaches(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("rendered:buildbot/buildbot-worker")
        self.expect_pod_status({
            "phase": "Pending",
            "conditions": [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable"}],
        })
        self.expect_pod_status({
            "phase": "Pending",
            "containerStatuses": [
                {"name": "buildbot-worker-87de7e", "state": {"waiting": {"reason": "ErrImagePull"}}}
            ],
        })
        self.expect_pod_delete_existing("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_not_found()

        d = worker.substantiate(None, FakeBuild())  # type: ignore[arg-type]
        self.reactor.advance(10)
        self.reactor.advance(10)
        self.assertFalse(d.called)
        worker_attach_d = worker.attached(FakeBot())
        self.assertTrue(await d)
        await worker_attach_d

    async def test_start_worker_status_server_error_then_attaches(self) -> None:
        worker = await self.setupWorker('worker')
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("rendered:buildbot/buildbot-worker")
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            code=503,
            content="Service Unavailable",
        )
        self.expect_pod_delete_existing("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_not_found()

        d = worker.substantiate(None, FakeBuild())  # type: ignore[arg-type]
        self.reactor.advance(10)
        self.assertFalse(d.called)
        worker_attach_d = worker.attached(FakeBot())
        self.assertTrue(await d)
        await worker_attach_d

    @defer.inlineCallbacks
    def test_start_worker_but_error(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()

        def create_pod(namespace: str, spec: dict[str, Any]) -> None:
            raise kubernetes.KubeJsonError(400, {'message': "yeah, but no"})

        with mock.patch.object(worker, '_create_pod', create_pod):
            with self.assertRaises(LatentWorkerFailedToSubstantiate):
                yield worker.substantiate(None, FakeBuild())
        self.assertEqual(worker.instance, None)

    @defer.inlineCallbacks
    def test_start_worker_but_error_spec(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')

        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup_error("rendered:buildbot/buildbot-worker")
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()

        with self.assertRaises(LatentWorkerFailedToSubstantiate):
            yield worker.substantiate(None, FakeBuild())
        self.assertEqual(worker.instance, None)

    @defer.inlineCallbacks
    def test_interpolate_renderables_for_new_build(self) -> InlineCallbacksType[None]:
        build1 = Properties(img_prop="image1")
        build2 = Properties(img_prop="image2")
        worker = yield self.setupWorker('worker', image=Interpolate("%(prop:img_prop)s"))

        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("image1")
        self.expect_pod_delete_existing("image1")
        self.expect_pod_status_not_found()

        yield worker.start_instance(build1)
        yield worker.stop_instance()
        self.assertTrue((yield worker.isCompatibleWithBuild(build2)))

    @defer.inlineCallbacks
    def test_reject_incompatible_build_while_running(self) -> InlineCallbacksType[None]:
        build1 = Properties(img_prop="image1")
        build2 = Properties(img_prop="image2")
        worker = yield self.setupWorker('worker', image=Interpolate("%(prop:img_prop)s"))

        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()
        self.expect_pod_startup("image1")
        self.expect_pod_delete_existing("image1")
        self.expect_pod_status_not_found()

        yield worker.start_instance(build1)
        self.assertFalse((yield worker.isCompatibleWithBuild(build2)))
        yield worker.stop_instance()

    @defer.inlineCallbacks
    def test_start_worker_delete_non_json_response(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')
        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            code=404,
            content="not json",
        )

        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()

        with self.assertRaises(LatentWorkerFailedToSubstantiate) as e:
            yield worker.substantiate(None, FakeBuild())
        self.assertIn("Failed to decode: not json", e.exception.args[0])

    @defer.inlineCallbacks
    def test_start_worker_delete_timeout(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker', missing_timeout=4)

        self.expect_pod_delete_existing("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_exists("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_exists("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_exists("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_exists("rendered:buildbot/buildbot-worker")
        self.expect_pod_status_exists("rendered:buildbot/buildbot-worker")

        d = worker.stop_instance()
        self.reactor.pump([0.5] * 20)
        with self.assertRaises(TimeoutError):
            yield d

    @defer.inlineCallbacks
    def test_start_worker_create_non_json_response(self) -> InlineCallbacksType[None]:
        worker = yield self.setupWorker('worker')

        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()

        expected_metadata = {"name": "buildbot-worker-87de7e"}
        expected_spec = {
            "affinity": {},
            "containers": [
                {
                    "name": "buildbot-worker-87de7e",
                    "image": "rendered:buildbot/buildbot-worker",
                    "env": [
                        {"name": "BUILDMASTER", "value": "buildbot-master"},
                        {"name": "BUILDMASTER_PROTOCOL", "value": "pb"},
                        {"name": "WORKERNAME", "value": "worker"},
                        {"name": "WORKERPASS", "value": "random_pw"},
                        {"name": "BUILDMASTER_PORT", "value": "1234"},
                    ],
                    "resources": {},
                    "volumeMounts": [],
                }
            ],
            "nodeSelector": {},
            "restartPolicy": "Never",
            "volumes": [],
        }

        self._http.expect(
            "post",
            "/api/v1/namespaces/default/pods",
            json={
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": expected_metadata,
                "spec": expected_spec,
            },
            code=200,
            content="not json",
        )
        self.expect_pod_delete_nonexisting()
        self.expect_pod_status_not_found()

        with self.assertRaises(LatentWorkerFailedToSubstantiate) as e:
            yield worker.substantiate(None, FakeBuild())
        self.assertIn("Failed to decode: not json", e.exception.args[0])

    @defer.inlineCallbacks
    def test_hardcoded_config_verify_is_forwarded(self) -> InlineCallbacksType[None]:
        config = KubeHardcodedConfig(
            master_url="https://kube.example.com", namespace="default", verify="/path/to/pem"
        )
        worker = yield self.setupWorker('worker', config=config)

        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            verify="/path/to/pem",
            code=200,
            content_json={},
        )
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            verify="/path/to/pem",
            code=404,
            content_json={"kind": "Status", "reason": "NotFound"},
        )

        yield worker.stop_instance()

    @defer.inlineCallbacks
    def test_hardcoded_config_verify_headers_is_forwarded(self) -> InlineCallbacksType[None]:
        config = KubeHardcodedConfig(
            master_url="https://kube.example.com",
            namespace="default",
            verify="/path/to/pem",
            headers={"Test": "10"},
        )
        worker = yield self.setupWorker('worker', config=config)

        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            headers={'Test': '10'},
            verify="/path/to/pem",
            code=200,
            content_json={},
        )
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            headers={'Test': '10'},
            verify="/path/to/pem",
            code=404,
            content_json={"kind": "Status", "reason": "NotFound"},
        )

        yield worker.stop_instance()

    @defer.inlineCallbacks
    def test_hardcoded_config_verify_bearer_token_is_rendered(self) -> InlineCallbacksType[None]:
        config = KubeHardcodedConfig(
            master_url="https://kube.example.com",
            namespace="default",
            verify="/path/to/pem",
            bearerToken=Interpolate("%(kw:test)s", test=10),
        )
        worker = yield self.setupWorker('worker', config=config)

        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            headers={"Authorization": "Bearer 10"},
            verify="/path/to/pem",
            code=200,
            content_json={},
        )
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            headers={"Authorization": "Bearer 10"},
            verify="/path/to/pem",
            code=404,
            content_json={"kind": "Status", "reason": "NotFound"},
        )

        yield worker.stop_instance()

    @defer.inlineCallbacks
    def test_hardcoded_config_verify_basicAuth_is_expanded(self) -> InlineCallbacksType[None]:
        config = KubeHardcodedConfig(
            master_url="https://kube.example.com",
            namespace="default",
            verify="/path/to/pem",
            basicAuth={'user': 'name', 'password': Interpolate("%(kw:test)s", test=10)},
        )
        worker = yield self.setupWorker('worker', config=config)

        self._http.expect(
            "delete",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e",
            params={"graceperiod": 0},
            headers={"Authorization": "Basic " + str(base64.b64encode(b"name:10"))},
            verify="/path/to/pem",
            code=200,
            content_json={},
        )
        self._http.expect(
            "get",
            "/api/v1/namespaces/default/pods/buildbot-worker-87de7e/status",
            headers={"Authorization": "Basic " + str(base64.b64encode(b"name:10"))},
            verify="/path/to/pem",
            code=404,
            content_json={"kind": "Status", "reason": "NotFound"},
        )

        yield worker.stop_instance()
