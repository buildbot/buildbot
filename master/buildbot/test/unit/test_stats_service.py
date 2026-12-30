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
from unittest import mock

from twisted.trial import unittest

from buildbot import config
from buildbot.errors import CaptureCallbackError
from buildbot.statistics import capture
from buildbot.statistics import stats_service
from buildbot.statistics import storage_backends
from buildbot.statistics.storage_backends.base import StatsStorageBase
from buildbot.statistics.storage_backends.influxdb_client import InfluxStorageService
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.fake import fakestats
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.steps import TestBuildStepMixin
from buildbot.test.util import logging

if TYPE_CHECKING:
    from buildbot.db.builds import BuildModel


class TestStatsServicesBase(TestReactorMixin, unittest.TestCase):
    BUILDER_NAMES = ['builder1', 'builder2']
    BUILDER_IDS = [1, 2]

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantMq=True, wantData=True, wantDb=True)

        await self.master.db.insert_test_data(
            [
                fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
            ]
            + [
                fakedb.Builder(id=builderid, name=name)
                for builderid, name in zip(self.BUILDER_IDS, self.BUILDER_NAMES)
            ]
        )

        self.stats_service = stats_service.StatsService(
            storage_backends=[fakestats.FakeStatsStorageService()], name="FakeStatsService"
        )
        await self.stats_service.setServiceParent(self.master)
        await self.master.startService()
        self.addCleanup(self.master.stopService)


class TestStatsServicesConfiguration(TestStatsServicesBase):
    async def test_reconfig_with_no_storage_backends(self) -> None:
        new_storage_backends: list[StatsStorageBase] = []
        await self.stats_service.reconfigService(new_storage_backends)
        self.checkEqual(new_storage_backends)

    async def test_reconfig_with_fake_storage_backend(self) -> None:
        new_storage_backends: list[StatsStorageBase] = [
            fakestats.FakeStatsStorageService(name='One'),
            fakestats.FakeStatsStorageService(name='Two'),
        ]
        await self.stats_service.reconfigService(new_storage_backends)
        self.checkEqual(new_storage_backends)

    async def test_reconfig_with_consumers(self) -> None:
        backend = fakestats.FakeStatsStorageService(name='One')
        backend.captures = [capture.CaptureProperty('test_builder', 'test')]
        new_storage_backends: list[StatsStorageBase] = [backend]

        await self.stats_service.reconfigService(new_storage_backends)
        await self.stats_service.reconfigService(new_storage_backends)
        self.assertEqual(len(self.master.mq.qrefs), 1)

    async def test_bad_configuration(self) -> None:
        # Reconfigure with a bad configuration.
        new_storage_backends: list[StatsStorageBase] = [mock.Mock()]
        with self.assertRaises(TypeError):
            await self.stats_service.reconfigService(new_storage_backends)

    def checkEqual(self, new_storage_backends: list[Any]) -> None:
        # Check whether the new_storage_backends was set in reconfigService
        registeredStorageServices = [
            s
            for s in self.stats_service.registeredStorageServices
            if isinstance(s, StatsStorageBase)
        ]
        for s in new_storage_backends:
            if s not in registeredStorageServices:
                raise AssertionError("reconfigService failed. Not all storage services registered.")


class TestInfluxDB(TestStatsServicesBase, logging.LoggingMixin):
    # Smooth test of influx db service. We don't want to force people to install influxdb, so we
    # just disable this unit test if the influxdb module is not installed,
    # using SkipTest

    async def test_influxdb_not_installed(self) -> None:
        captures: list[capture.Capture] = [capture.CaptureProperty('test_builder', 'test')]
        try:
            # Try to import
            import influxdb  # noqa: PLC0415

            # consume it somehow to please pylint
            _ = influxdb
        except ImportError:
            with self.assertRaises(config.ConfigErrors):
                InfluxStorageService(
                    "fake_url", 12345, "fake_user", "fake_password", "fake_db", captures
                )

        # if instead influxdb is installed, then initialize it - no errors
        # should be realized
        else:
            new_storage_backends: list[StatsStorageBase] = [
                InfluxStorageService(
                    "fake_url", 12345, "fake_user", "fake_password", "fake_db", captures
                )
            ]
            await self.stats_service.reconfigService(new_storage_backends)

    async def test_influx_storage_service_fake_install(self) -> None:
        # use a fake InfluxDBClient to test InfluxStorageService in systems which
        # don't have influxdb installed. Primarily useful for test coverage.
        self.patch(storage_backends.influxdb_client, 'InfluxDBClient', fakestats.FakeInfluxDBClient)
        captures: list[capture.Capture] = [capture.CaptureProperty('test_builder', 'test')]
        new_storage_backends: list[StatsStorageBase] = [
            InfluxStorageService(
                "fake_url",
                "fake_port",  # type: ignore[arg-type]
                "fake_user",
                "fake_password",
                "fake_db",
                captures,
            )
        ]
        await self.stats_service.reconfigService(new_storage_backends)

    def test_influx_storage_service_post_value(self) -> None:
        # test the thd_postStatsValue method of InfluxStorageService
        self.patch(storage_backends.influxdb_client, 'InfluxDBClient', fakestats.FakeInfluxDBClient)
        svc = InfluxStorageService(
            "fake_url",
            "fake_port",  # type: ignore[arg-type]
            "fake_user",
            "fake_password",
            "fake_db",
            "fake_stats",  # type: ignore[arg-type]
        )
        post_data = {'name': 'test', 'value': 'test'}
        context = {'x': 'y'}
        svc.thd_postStatsValue(post_data, "test_series_name", context)
        data = {
            'measurement': "test_series_name",
            'fields': {"name": "test", "value": "test"},
            'tags': {'x': 'y'},
        }
        points = [data]
        self.assertEqual(svc.client.points, points)

    def test_influx_service_not_inited(self) -> None:
        self.setUpLogging()
        self.patch(storage_backends.influxdb_client, 'InfluxDBClient', fakestats.FakeInfluxDBClient)
        svc = InfluxStorageService(
            "fake_url",
            "fake_port",  # type: ignore[arg-type]
            "fake_user",
            "fake_password",
            "fake_db",
            "fake_stats",  # type: ignore[arg-type]
        )
        svc._inited = False
        svc.thd_postStatsValue("test", "test", "test")  # type: ignore[arg-type]
        self.assertLogged("Service.*not initialized")


class TestStatsServicesConsumers(TestBuildStepMixin, TestStatsServicesBase):
    """
    Test the stats service from a fake step
    """

    async def setUp(self) -> None:  # type: ignore[override]
        await super().setUp()
        self.routingKey: tuple[str | None, ...] = (  # type: ignore[assignment]
            "builders",
            self.BUILDER_IDS[0],
            "builds",
            1,
            "finished",
        )
        self.master.mq.verifyMessages = False

    async def setupBuild(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.Worker(id=1, name='wrk'),
            fakedb.Buildset(id=8822),
            fakedb.BuildRequest(
                id=1,
                buildsetid=8822,
                builderid=self.BUILDER_IDS[0],
            ),
            fakedb.Build(
                id=1,
                masterid=fakedb.FakeDBConnector.MASTER_ID,
                workerid=1,
                builderid=self.BUILDER_IDS[0],
                buildrequestid=1,
                number=1,
            ),
        ])

    async def setupFakeStorage(self, captures: list[capture.Capture]) -> None:
        self.fake_storage_service = fakestats.FakeStatsStorageService()
        self.fake_storage_service.captures = captures
        await self.stats_service.reconfigService([self.fake_storage_service])

    def get_dict(self, build: BuildModel) -> dict[str, Any]:
        return {
            "buildid": 1,
            "number": build.number,
            "builderid": build.builderid,
            "buildrequestid": build.buildrequestid,
            "workerid": build.workerid,
            "masterid": build.masterid,
            "started_at": build.started_at,
            "complete": True,
            "complete_at": build.complete_at,
            "state_string": '',
            "results": 0,
        }

    async def end_build_call_consumers(self) -> None:
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build = await self.master.db.builds.getBuild(buildid=1)
        assert build is not None
        self.master.mq.callConsumer(self.routingKey, self.get_dict(build))  # type: ignore[arg-type]

    async def test_property_capturing(self) -> None:
        await self.setupFakeStorage([capture.CaptureProperty('builder1', 'test_name')])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.end_build_call_consumers()

        self.assertEqual(
            [
                (
                    {'name': 'test_name', 'value': 'test_value'},
                    'builder1-test_name',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_property_capturing_all_builders(self) -> None:
        await self.setupFakeStorage([capture.CapturePropertyAllBuilders('test_name')])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.end_build_call_consumers()

        self.assertEqual(
            [
                (
                    {'name': 'test_name', 'value': 'test_value'},
                    'builder1-test_name',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_property_capturing_regex(self) -> None:
        await self.setupFakeStorage([capture.CaptureProperty('builder1', 'test_n.*', regex=True)])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.end_build_call_consumers()

        self.assertEqual(
            [
                (
                    {'name': 'test_name', 'value': 'test_value'},
                    'builder1-test_name',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_property_capturing_error(self) -> None:
        await self.setupFakeStorage([capture.CaptureProperty('builder1', 'test')])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build = await self.master.db.builds.getBuild(buildid=1)
        cap = self.fake_storage_service.captures[0]
        with self.assertRaises(CaptureCallbackError):
            assert build is not None
            await cap.consume(self.routingKey, self.get_dict(build))

    async def test_property_capturing_alt_callback(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> str:
            return 'test_value'

        await self.setupFakeStorage([capture.CaptureProperty('builder1', 'test_name', cb)])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.end_build_call_consumers()

        self.assertEqual(
            [
                (
                    {'name': 'test_name', 'value': 'test_value'},
                    'builder1-test_name',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_build_start_time_capturing(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildStartTime('builder1')])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual(
            'start-time', next(iter(self.fake_storage_service.stored_data[0][0].keys()))
        )

    async def test_build_start_time_capturing_all_builders(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildStartTimeAllBuilders()])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual(
            'start-time', next(iter(self.fake_storage_service.stored_data[0][0].keys()))
        )

    async def test_build_start_time_capturing_alt_callback(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> str:
            return '2015-07-08T01:45:17.391018'

        await self.setupFakeStorage([capture.CaptureBuildStartTime('builder1', cb)])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual(
            'start-time', next(iter(self.fake_storage_service.stored_data[0][0].keys()))
        )

    async def test_build_end_time_capturing(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildEndTime('builder1')])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual('end-time', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_end_time_capturing_all_builders(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildEndTimeAllBuilders()])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual('end-time', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_end_time_capturing_alt_callback(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> str:
            return '2015-07-08T01:45:17.391018'

        await self.setupFakeStorage([capture.CaptureBuildEndTime('builder1', cb)])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual('end-time', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def build_time_capture_helper(self, time_type: str, cb: Any = None) -> None:
        await self.setupFakeStorage([
            capture.CaptureBuildDuration('builder1', report_in=time_type, callback=cb)
        ])
        await self.setupBuild()
        await self.end_build_call_consumers()

    async def test_build_duration_capturing_seconds(self) -> None:
        await self.build_time_capture_helper('seconds')
        self.assertEqual('duration', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_duration_capturing_minutes(self) -> None:
        await self.build_time_capture_helper('minutes')
        self.assertEqual('duration', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_duration_capturing_hours(self) -> None:
        await self.build_time_capture_helper('hours')
        self.assertEqual('duration', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    def test_build_duration_report_in_error(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            capture.CaptureBuildDuration('builder1', report_in='foobar')

    async def test_build_duration_capturing_alt_callback(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> int:
            return 10

        await self.build_time_capture_helper('seconds', cb)
        self.assertEqual('duration', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_duration_capturing_all_builders(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildDurationAllBuilders()])
        await self.setupBuild()
        await self.end_build_call_consumers()

        self.assertEqual('duration', next(iter(self.fake_storage_service.stored_data[0][0].keys())))

    async def test_build_times_capturing_error(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> None:
            raise TypeError

        await self.setupFakeStorage([capture.CaptureBuildStartTime('builder1', cb)])
        await self.setupBuild()
        await self.master.db.builds.setBuildProperty(1, 'test_name', 'test_value', 'test_source')
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build = await self.master.db.builds.getBuild(buildid=1)
        cap = self.fake_storage_service.captures[0]
        with self.assertRaises(CaptureCallbackError):
            assert build is not None
            await cap.consume(self.routingKey, self.get_dict(build))

        await self.setupFakeStorage([capture.CaptureBuildEndTime('builder1', cb)])
        cap = self.fake_storage_service.captures[0]

        with self.assertRaises(CaptureCallbackError):
            await cap.consume(self.routingKey, self.get_dict(build))

        await self.setupFakeStorage([capture.CaptureBuildDuration('builder1', callback=cb)])
        cap = self.fake_storage_service.captures[0]

        with self.assertRaises(CaptureCallbackError):
            await cap.consume(self.routingKey, self.get_dict(build))

    async def test_yield_metrics_value(self) -> None:
        await self.setupFakeStorage([capture.CaptureBuildStartTime('builder1')])
        await self.setupBuild()
        await self.end_build_call_consumers()
        await self.stats_service.yieldMetricsValue('test', {'test': 'test'}, 1)

        build_data = await self.stats_service.master.data.get(('builds', 1))
        routingKey = ("stats-yieldMetricsValue", "stats-yield-data")

        msg = {'data_name': 'test', 'post_data': {'test': 'test'}, 'build_data': build_data}

        exp = [(routingKey, msg)]
        self.stats_service.master.mq.assertProductions(exp)

    async def test_capture_data(self) -> None:
        await self.setupFakeStorage([capture.CaptureData('test', 'builder1')])
        await self.setupBuild()
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build_data = await self.stats_service.master.data.get(('builds', 1))

        msg = {'data_name': 'test', 'post_data': {'test': 'test'}, 'build_data': build_data}

        routingKey = ("stats-yieldMetricsValue", "stats-yield-data")
        self.master.mq.callConsumer(routingKey, msg)
        self.assertEqual(
            [
                (
                    {'test': 'test'},
                    'builder1-test',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_capture_data_all_builders(self) -> None:
        await self.setupFakeStorage([capture.CaptureDataAllBuilders('test')])
        await self.setupBuild()
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build_data = await self.stats_service.master.data.get(('builds', 1))

        msg = {'data_name': 'test', 'post_data': {'test': 'test'}, 'build_data': build_data}

        routingKey = ("stats-yieldMetricsValue", "stats-yield-data")
        self.master.mq.callConsumer(routingKey, msg)
        self.assertEqual(
            [
                (
                    {'test': 'test'},
                    'builder1-test',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_capture_data_alt_callback(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> dict[str, str]:
            return {'test': 'test'}

        await self.setupFakeStorage([capture.CaptureData('test', 'builder1', cb)])
        await self.setupBuild()
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build_data = await self.stats_service.master.data.get(('builds', 1))

        msg = {'data_name': 'test', 'post_data': {'test': 'test'}, 'build_data': build_data}

        routingKey = ("stats-yieldMetricsValue", "stats-yield-data")
        self.master.mq.callConsumer(routingKey, msg)
        self.assertEqual(
            [
                (
                    {'test': 'test'},
                    'builder1-test',
                    {'build_number': '1', 'builder_name': 'builder1'},
                )
            ],
            self.fake_storage_service.stored_data,
        )

    async def test_capture_data_error(self) -> None:
        def cb(*args: Any, **kwargs: Any) -> None:
            raise TypeError

        await self.setupFakeStorage([capture.CaptureData('test', 'builder1', cb)])
        await self.setupBuild()
        await self.master.db.builds.finishBuild(buildid=1, results=0)
        build_data = await self.stats_service.master.data.get(('builds', 1))

        msg = {'data_name': 'test', 'post_data': {'test': 'test'}, 'build_data': build_data}

        routingKey = ("stats-yieldMetricsValue", "stats-yield-data")
        cap = self.fake_storage_service.captures[0]
        with self.assertRaises(CaptureCallbackError):
            await cap.consume(routingKey, msg)
