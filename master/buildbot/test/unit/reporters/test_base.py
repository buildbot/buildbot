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

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.config.errors import capture_config_errors
from buildbot.process.results import FAILURE
from buildbot.reporters.base import ReporterBase
from buildbot.reporters.generators.build import BuildStatusGenerator
from buildbot.reporters.generators.worker import WorkerMissingGenerator
from buildbot.reporters.message import MessageFormatter
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.test.util.logging import LoggingMixin
from buildbot.test.util.reporter import ReporterTestMixin

if TYPE_CHECKING:
    from buildbot.interfaces import IReportGenerator
    from buildbot.master import BuildMaster
    from buildbot.reporters.utils import Report
    from buildbot.util.twisted import InlineCallbacksType


class TestException(Exception):
    pass


class TestReporterBase(
    ConfigErrorsMixin, TestReactorMixin, LoggingMixin, unittest.TestCase, ReporterTestMixin
):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.setup_reporter_test()
        self.setUpLogging()
        self.master = yield fakemaster.make_master(self, wantData=True, wantDb=True, wantMq=True)

    @defer.inlineCallbacks
    def setupNotifier(self, generators: list[Any]) -> InlineCallbacksType[Any]:
        mn = ReporterBase(generators=generators)  # type: ignore[abstract]
        mn.sendMessage = mock.Mock(spec=mn.sendMessage)  # type: ignore[method-assign]
        mn.sendMessage.return_value = "<message>"
        yield mn.setServiceParent(self.master)
        yield mn.startService()
        return mn

    @defer.inlineCallbacks
    def setup_build_message(self, **kwargs: Any) -> InlineCallbacksType[Any]:
        build = yield self.insert_build_finished(FAILURE)
        buildset = yield self.get_inserted_buildset()

        formatter = mock.Mock(spec=MessageFormatter)
        formatter.format_message_for_build.return_value = {
            "body": "body",
            "type": "text",
            "subject": "subject",
            "extra_info": None,
        }
        formatter.want_properties = False
        formatter.want_steps = False
        formatter.want_logs = False
        formatter.want_logs_content = False
        generator = BuildStatusGenerator(message_formatter=formatter, **kwargs)

        mn = yield self.setupNotifier(generators=[generator])

        yield mn._got_event(('builds', 20, 'finished'), build)
        return (mn, build, buildset, formatter)

    def setup_mock_generator(self, events_filter: list[tuple[str | None, ...]]) -> mock.Mock:
        gen = mock.Mock()
        gen.wanted_event_keys = events_filter
        gen.generate_name = lambda: '<name>'
        return gen

    def test_check_config_raises_error_when_generators_not_list(self) -> None:
        with self.assertRaisesConfigError('ReporterBase: generators argument must be a list'):
            ReporterBase(generators='abc')  # type: ignore[abstract]

    def test_check_config_collects_error_when_generators_not_list(self) -> None:
        with capture_config_errors() as errors:
            ReporterBase(generators='abc')  # type: ignore[abstract]
        self.assertConfigError(errors, 'ReporterBase: generators argument must be a list')

    @defer.inlineCallbacks
    def test_buildMessage_nominal(self) -> InlineCallbacksType[None]:
        mn, build, buildset, formatter = yield self.setup_build_message(mode=("failing",))

        formatter.format_message_for_build.assert_called_with(
            self.master, mock.ANY, is_buildset=False, mode=('failing',), users=['me@foo']
        )
        sent_build = formatter.format_message_for_build.call_args.args[1]
        self.assertEqual({k: sent_build[k] for k in build}, build)

        report = {
            'body': 'body',
            'subject': 'subject',
            'type': 'text',
            "extra_info": None,
            'results': FAILURE,
            'builds': [sent_build],
            "buildset": buildset,
            'users': ['me@foo'],
            'patches': [],
            'logs': [],
        }

        self.assertEqual(mn.sendMessage.call_count, 1)
        mn.sendMessage.assert_called_with([report])

    async def test_generators_do_not_share_fetched_log_contents(self) -> None:
        build = await self.insert_build_finished(FAILURE)

        def make_generator(want_logs_content: bool) -> BuildStatusGenerator:
            formatter = mock.Mock(spec=MessageFormatter)
            formatter.format_message_for_build.return_value = {
                "body": "body",
                "type": "text",
                "subject": "subject",
                "extra_info": None,
            }
            formatter.want_properties = False
            formatter.want_steps = True
            formatter.want_logs = True
            formatter.want_logs_content = want_logs_content
            return BuildStatusGenerator(mode=("failing",), message_formatter=formatter)

        mn = await self.setupNotifier(generators=[make_generator(True), make_generator(False)])
        await mn._got_event(('builds', 20, 'finished'), build)

        reports = mn.sendMessage.call_args.args[0]
        self.assertEqual(reports[0]['logs'][0]['logid'], 60)
        self.assertEqual(reports[1]['logs'], [])
        self.assertNotIn('steps', build)

    @defer.inlineCallbacks
    def test_worker_missing_sends_message(self) -> InlineCallbacksType[None]:
        generator = WorkerMissingGenerator(workers=['myworker'])
        mn = yield self.setupNotifier(generators=[generator])

        worker_dict = {
            'name': 'myworker',
            'notify': ["workeradmin@example.org"],
            'workerinfo': {"admin": "myadmin"},
            'last_connection': "yesterday",
        }
        yield mn._got_event(('workers', 98, 'missing'), worker_dict)

        self.assertEqual(mn.sendMessage.call_count, 1)

    @defer.inlineCallbacks
    def test_generators_subscribes_events(self) -> InlineCallbacksType[None]:
        gen1 = self.setup_mock_generator([('fake1', None, None)])

        yield self.setupNotifier(generators=[gen1])
        self.assertEqual(len(self.master.mq.qrefs), 1)
        self.assertEqual(self.master.mq.qrefs[0].filter, ('fake1', None, None))

    @defer.inlineCallbacks
    def test_generators_subscribes_equal_events_once(self) -> InlineCallbacksType[None]:
        gen1 = self.setup_mock_generator([('fake1', None, None)])
        gen2 = self.setup_mock_generator([('fake1', None, None)])

        yield self.setupNotifier(generators=[gen1, gen2])
        self.assertEqual(len(self.master.mq.qrefs), 1)
        self.assertEqual(self.master.mq.qrefs[0].filter, ('fake1', None, None))

    @defer.inlineCallbacks
    def test_generators_subscribes_equal_different_events_once(self) -> InlineCallbacksType[None]:
        gen1 = self.setup_mock_generator([('fake1', None, None)])
        gen2 = self.setup_mock_generator([('fake2', None, None)])

        yield self.setupNotifier(generators=[gen1, gen2])
        self.assertEqual(len(self.master.mq.qrefs), 2)
        self.assertEqual(self.master.mq.qrefs[0].filter, ('fake1', None, None))
        self.assertEqual(self.master.mq.qrefs[1].filter, ('fake2', None, None))

    @defer.inlineCallbacks
    def test_generators_unsubscribes_on_stop_service(self) -> InlineCallbacksType[None]:
        gen1 = self.setup_mock_generator([('fake1', None, None)])

        notifier = yield self.setupNotifier(generators=[gen1])
        yield notifier.stopService()
        self.assertEqual(len(self.master.mq.qrefs), 0)

    @defer.inlineCallbacks
    def test_generators_resubscribes_on_reconfig(self) -> InlineCallbacksType[None]:
        gen1 = self.setup_mock_generator([('fake1', None, None)])
        gen2 = self.setup_mock_generator([('fake2', None, None)])

        notifier = yield self.setupNotifier(generators=[gen1])
        self.assertEqual(len(self.master.mq.qrefs), 1)
        self.assertEqual(self.master.mq.qrefs[0].filter, ('fake1', None, None))

        yield notifier.reconfigService(generators=[gen2])
        self.assertEqual(len(self.master.mq.qrefs), 1)
        self.assertEqual(self.master.mq.qrefs[0].filter, ('fake2', None, None))

    @defer.inlineCallbacks
    def test_reporter_waits_for_subclass_reconfiguration(self) -> InlineCallbacksType[None]:
        configured: defer.Deferred[None] = defer.Deferred()
        in_flight: defer.Deferred[str] = defer.Deferred()
        self.master.mq.verifyMessages = False

        class TestReporter(ReporterBase):
            def checkConfig(  # type: ignore[override]
                self, generators: list[IReportGenerator], destination: str = ""
            ) -> None:
                super().checkConfig(generators)

            @defer.inlineCallbacks
            def reconfigService(  # type: ignore[override]
                self, generators: list[IReportGenerator], destination: str = ""
            ) -> InlineCallbacksType[None]:
                yield super().reconfigService(generators)
                if destination == "new":
                    yield configured
                self.destination = destination

            def sendMessage(self, reports: list[Report]) -> None:
                destinations.extend((self.destination, report) for report in reports)

        destinations: list[tuple[str, Report]] = []
        gen = self.setup_mock_generator([('builds', None, None)])
        gen.generate.side_effect = lambda master, reporter, key, msg: (
            in_flight if key[2] == 'in-flight' else key[2]
        )
        notifier = TestReporter(generators=[gen], destination="old")
        yield notifier.setServiceParent(self.master)
        yield notifier.startService()

        new_gen = self.setup_mock_generator([('builds', None, None)])
        new_gen.generate.side_effect = gen.generate.side_effect
        new_config = TestReporter(generators=[new_gen], destination="new")
        self.master.mq.callConsumer(('builds', '20', 'in-flight'), {'buildrequestid': 1})
        self.master.mq.callConsumer(('builds', '21', 'independent'), {'buildrequestid': 2})
        self.assertEqual(destinations, [("old", "independent")])

        reload = notifier.reconfigServiceWithSibling(new_config)
        self.assertNoResult(reload)

        # An existing subscription remains active while the previous report drains.
        self.master.mq.callConsumer(('builds', '20', 'new'), {'buildrequestid': 1})
        in_flight.callback('in-flight')

        # The base has switched generators but the subclass has yet to switch transport.
        self.master.mq.callConsumer(('builds', '20', 'finished'), {'buildrequestid': 1})
        destinations_during_reload = list(destinations)
        configured.callback(None)

        yield reload
        yield self.master.mq.wait_consumed()
        self.assertEqual(destinations_during_reload, [("old", "independent"), ("old", "in-flight")])
        self.assertEqual(
            destinations,
            [("old", "independent"), ("old", "in-flight"), ("new", "new"), ("new", "finished")],
        )

    @defer.inlineCallbacks
    def test_generator_throw_exception_on_generate(self) -> InlineCallbacksType[None]:
        gen = self.setup_mock_generator([('fake1', None, None)])

        @defer.inlineCallbacks
        def generate_throw(*args: Any, **kwargs: Any) -> InlineCallbacksType[None]:
            raise TestException()

        gen.generate = generate_throw

        notifier = yield self.setupNotifier(generators=[gen])

        yield notifier._got_event(('fake1', None, None), {})

        self.assertEqual(len(self.flushLoggedErrors(TestException)), 1)
        self.assertLogged('Got exception when handling reporter events')

    @defer.inlineCallbacks
    def test_reports_sent_in_order_despite_slow_generator(self) -> InlineCallbacksType[None]:
        gen = self.setup_mock_generator([('builds', None, None)])

        notifier = yield self.setupNotifier(generators=[gen])

        # Handle an event when generate is slow
        gen.generate = slow_generate = mock.Mock(return_value=defer.Deferred())
        notifier._got_event(('builds', None, None), {'buildrequestid': 1})
        notifier.sendMessage.assert_not_called()

        # Then handle an event when generate is fast
        gen.generate = mock.Mock(return_value=defer.Deferred())
        gen.generate.return_value.callback(2)
        notifier._got_event(('builds', None, None), {'buildrequestid': 1})

        # sendMessage still not called
        notifier.sendMessage.assert_not_called()

        # Have the slow generate finish
        slow_generate.return_value.callback(1)

        # Now sendMessage should have been called two times
        self.assertEqual(notifier.sendMessage.call_args_list, [mock.call([1]), mock.call([2])])

    @defer.inlineCallbacks
    def test_reports_sent_in_order_despite_multiple_slow_generators(
        self,
    ) -> InlineCallbacksType[None]:
        gen = self.setup_mock_generator([('buildrequests', None, None)])
        gen2 = self.setup_mock_generator([('builds', None, None)])

        notifier = yield self.setupNotifier(generators=[gen, gen2])

        # This makes it possible to mock generate calls in arbitrary order
        mock_generate_calls = {  # type: ignore[var-annotated]
            'buildrequests': {1: {'new': defer.Deferred()}},
            'builds': {1: {'new': defer.Deferred(), 'finished': defer.Deferred()}},
        }

        def mock_generate(
            _1: BuildMaster, _2: ReporterBase, key: tuple[str, ...], msg: dict[str, Any]
        ) -> defer.Deferred[Any]:
            return mock_generate_calls[key[0]][msg['buildrequestid']][key[2]]

        gen.generate = mock.Mock(side_effect=mock_generate)
        gen2.generate = mock.Mock(side_effect=mock_generate)

        # Handle an event when generate is very slow
        notifier._got_event(('buildrequests', None, 'new'), {'buildrequestid': 1})

        # Handle an event when generate is also slow
        notifier._got_event(('builds', None, 'new'), {'buildrequestid': 1})

        # Handle an event when generate is fast
        mock_generate_calls['builds'][1]['finished'].callback(3)
        notifier._got_event(('builds', None, 'finished'), {'buildrequestid': 1})

        # Finish generate call for second event
        mock_generate_calls['builds'][1]['new'].callback(2)

        # sendMessage still not called
        notifier.sendMessage.assert_not_called()

        # Finish generate call for first event
        mock_generate_calls['buildrequests'][1]['new'].callback(1)

        # Now sendMessage should have been called three times in given order
        self.assertEqual(
            notifier.sendMessage.call_args_list, [mock.call([1]), mock.call([2]), mock.call([3])]
        )

    @defer.inlineCallbacks
    def test_reports_sent_in_order_and_asap_for_multiple_builds(self) -> InlineCallbacksType[None]:
        gen = self.setup_mock_generator([('builds', None, None)])

        notifier = yield self.setupNotifier(generators=[gen])

        # This makes it possible to mock generate calls in arbitrary order
        mock_generate_calls = {  # type: ignore[var-annotated]
            'builds': {
                1: {'new': defer.Deferred(), 'finished': defer.Deferred()},
                2: {'new': defer.Deferred(), 'finished': defer.Deferred()},
            }
        }

        def mock_generate(
            _1: BuildMaster, _2: ReporterBase, key: tuple[str, ...], msg: dict[str, Any]
        ) -> defer.Deferred[Any]:
            return mock_generate_calls[key[0]][msg['buildrequestid']][key[2]]

        gen.generate = mock.Mock(side_effect=mock_generate)

        # Handle an event (for first build) when generate is slow
        notifier._got_event(('builds', None, 'new'), {'buildrequestid': 1})
        notifier.sendMessage.assert_not_called()

        # Handle an event (for second build) when generate is fast
        mock_generate_calls['builds'][2]['new'].callback(21)
        notifier._got_event(('builds', None, 'new'), {'buildrequestid': 2})

        # Handle an event (for first build) when generate is fast
        mock_generate_calls['builds'][1]['finished'].callback(12)
        notifier._got_event(('builds', None, 'finished'), {'buildrequestid': 1})

        # Handle an event (for second build) when generate is fast
        mock_generate_calls['builds'][2]['finished'].callback(22)
        notifier._got_event(('builds', None, 'finished'), {'buildrequestid': 2})

        # Finish generate call for first event
        mock_generate_calls['builds'][1]['new'].callback(11)

        # Now sendMessage should have been called four times in given order
        self.assertEqual(
            notifier.sendMessage.call_args_list,
            [mock.call([21]), mock.call([22]), mock.call([11]), mock.call([12])],
        )
