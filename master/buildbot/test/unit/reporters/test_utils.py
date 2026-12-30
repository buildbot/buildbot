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

import datetime
import textwrap
from typing import TYPE_CHECKING
from typing import Any
from unittest.mock import patch

from dateutil.tz import tzutc
from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.process.results import FAILURE
from buildbot.process.results import RETRY
from buildbot.process.results import SUCCESS
from buildbot.reporters import utils
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import logging
from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from collections.abc import Callable

    from buildbot.db.changes import ChangeModel


def sort_builds(builds: list[utils.ReportBuild]) -> list[utils.ReportBuild]:
    return sorted(builds, key=lambda key: key['buildid'])


class TestDataUtils(TestReactorMixin, logging.LoggingMixin, unittest.TestCase):
    LOGCONTENT = textwrap.dedent("""\
        line zero
        line 1""")

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantData=True, wantDb=True, wantMq=True)

    async def setupDb(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.Master(id=92),
            fakedb.Worker(id=13, name='wrk'),
            fakedb.Buildset(id=97, results=SUCCESS, reason="testReason0"),
            fakedb.Buildset(id=98, results=SUCCESS, reason="testReason1"),
            fakedb.Buildset(id=99, results=SUCCESS, reason="testReason2", parent_buildid=21),
            fakedb.Builder(id=80, name='Builder1'),
            fakedb.Builder(id=81, name='Builder2'),
            fakedb.BuildRequest(id=9, buildsetid=97, builderid=80),
            fakedb.BuildRequest(id=10, buildsetid=97, builderid=80),
            fakedb.BuildRequest(id=11, buildsetid=98, builderid=80),
            fakedb.BuildRequest(id=12, buildsetid=98, builderid=80),
            fakedb.BuildRequest(id=13, buildsetid=99, builderid=81),
            fakedb.Build(
                id=18,
                number=0,
                builderid=80,
                buildrequestid=9,
                workerid=13,
                masterid=92,
                results=FAILURE,
                complete_at=1304262223,
            ),
            fakedb.Build(
                id=19,
                number=1,
                builderid=80,
                buildrequestid=10,
                workerid=13,
                masterid=92,
                results=RETRY,
                complete_at=1304262223,
            ),
            fakedb.Build(
                id=20,
                number=2,
                builderid=80,
                buildrequestid=11,
                workerid=13,
                masterid=92,
                results=SUCCESS,
                complete_at=1304262223,
            ),
            fakedb.Build(
                id=21,
                number=3,
                builderid=80,
                buildrequestid=12,
                workerid=13,
                masterid=92,
                results=SUCCESS,
                complete_at=1304262223,
            ),
            fakedb.Build(
                id=22,
                number=1,
                builderid=81,
                buildrequestid=13,
                workerid=13,
                masterid=92,
                results=SUCCESS,
                complete_at=1304262223,
            ),
            fakedb.BuildsetSourceStamp(buildsetid=98, sourcestampid=234),
            fakedb.SourceStamp(id=234),
            fakedb.Change(
                changeid=13,
                branch='trunk',
                revision='9283',
                author='me@foo',
                repository='svn://...',
                codebase='cbsvn',
                project='world-domination',
                sourcestampid=234,
            ),
            fakedb.Patch(
                id=99,
                patch_base64='aGVsbG8sIHdvcmxk',
                patch_author='him@foo',
                patch_comment='foo',
                subdir='/foo',
                patchlevel=3,
            ),
            fakedb.SourceStamp(id=235, patchid=99),
        ])
        for _id in (20, 21):
            await self.master.db.insert_test_data([
                fakedb.BuildProperty(buildid=_id, name="workername", value="wrk"),
                fakedb.BuildProperty(buildid=_id, name="reason", value="because"),
                fakedb.BuildProperty(buildid=_id, name="owner", value="him"),
                fakedb.Step(id=100 + _id, number=29, buildid=_id, name="step1"),
                fakedb.Step(id=200 + _id, number=30, buildid=_id, name="step2"),
                fakedb.Log(
                    id=60 + _id,
                    stepid=100 + _id,
                    name='stdio',
                    slug='stdio',
                    type='s',
                    num_lines=2,
                ),
                fakedb.LogChunk(
                    logid=60 + _id,
                    first_line=0,
                    last_line=1,
                    compressed=0,
                    content=self.LOGCONTENT,
                ),
            ])

        @async_to_deferred
        async def getChangesForBuild(buildid: int) -> list[ChangeModel]:
            assert buildid == 20
            ch = await self.master.db.changes.getChange(13)
            if ch is None:
                return []
            return [ch]

        self.master.db.changes.getChangesForBuild = getChangesForBuild  # type: ignore[method-assign]

    @parameterized.expand([
        ('disabled', 'log', 'step', False, False),
        ('enabled', 'log', 'step', True, True),
        ('empty_list', 'log', 'step', [], False),
        ('name_no_match', 'log', 'step', ['log2'], False),
        ('name_match', 'log', 'step', ['log'], True),
        ('name_match_step_no_match', 'log', 'step', ['step2.log'], False),
        ('name_no_match_step_match', 'log', 'step', ['step.log2'], False),
        ('name_match_step_match', 'log', 'step', ['step.log'], True),
    ])
    def test_should_attach_log(
        self, name: str, log_name: str, step_name: str, log_config: list[str] | bool, expected: bool
    ) -> None:
        log: utils.ReportLog = {
            'logid': 1,
            'name': log_name,
            'slug': log_name,
            'stepid': 1,
            'complete': True,
            'num_lines': 0,
            'type': 's',
            'stepname': step_name,
            'url': '',
            'url_raw': '',
            'url_raw_inline': '',
        }
        self.assertEqual(utils.should_attach_log(log_config, log), expected)

    @parameterized.expand([
        ('add_logs_unset', None, ['b'], ['b']),
        ('add_logs_false', False, True, True),
        ('add_logs_true', True, False, True),
        ('formatter_true', ['a'], True, True),
        ('formatter_false', ['a'], False, ['a']),
        ('both_lists', ['a'], ['b'], ['a', 'b']),
        ('add_logs_empty', [], False, []),
    ])
    def test_resolve_want_log_content(
        self,
        name: str,
        add_logs: list[str] | bool | None,
        formatter_want_logs_content: list[str] | bool,
        expected: list[str] | bool,
    ) -> None:
        self.assertEqual(
            utils._resolve_want_log_content(add_logs, formatter_want_logs_content), expected
        )

    async def test_getDetailsForBuildset(self) -> None:
        await self.setupDb()
        res = await utils.getDetailsForBuildset(
            self.master,  # type: ignore[arg-type]
            98,
            want_properties=True,
            want_steps=True,
            want_previous_build=True,
        )
        self.assertEqual(len(res['builds']), 2)

        res['builds'] = sort_builds(res['builds'])

        build1 = res['builds'][0]
        build2 = res['builds'][1]
        buildset = res['buildset']
        self.assertEqual(
            build1['properties'],
            {
                'reason': ('because', 'fakedb'),
                'owner': ('him', 'fakedb'),
                'workername': ('wrk', 'fakedb'),
            },
        )
        self.assertEqual(len(build1['steps']), 2)
        self.assertEqual(build1['buildid'], 20)
        self.assertEqual(build2['buildid'], 21)
        self.assertEqual(buildset['bsid'], 98)

        # make sure prev_build was computed
        self.assertEqual(build1['prev_build']['buildid'], 18)  # type: ignore[index]
        self.assertEqual(build2['prev_build']['buildid'], 20)  # type: ignore[index]

    def record_data_queries(self) -> list[tuple[tuple[Any, ...], list[tuple[str, str, Any]]]]:
        data_get = self.master.data.get
        queries: list[tuple[tuple[Any, ...], list[tuple[str, str, Any]]]] = []

        def recording_get(path: tuple[Any, ...], *args: Any, **kwargs: Any) -> defer.Deferred[Any]:
            filters = kwargs.get('filters') or []
            queries.append((path, [(f.field, f.op, f.values) for f in filters]))
            return data_get(path, *args, **kwargs)

        self.patch(self.master.data, 'get', recording_get)
        return queries

    async def test_get_details_for_buildset_fetches_builds_in_one_query(self) -> None:
        await self.setupDb()
        queries = self.record_data_queries()

        res = await utils.getDetailsForBuildset(self.master, 98)  # type: ignore[arg-type]

        self.assertEqual(
            [query for query in queries if 'builds' in query[0]],
            [(('builds',), [('buildrequestid', 'eq', [11, 12])])],
        )
        self.assertEqual([build['buildid'] for build in res['builds']], [20, 21])

    async def test_get_details_for_builds_fetches_builders_in_one_query(self) -> None:
        await self.setupDb()
        buildset = await self.master.data.get(('buildsets', 97))
        builds = [await self.master.data.get(('builds', _id)) for _id in (18, 19, 22)]
        queries = self.record_data_queries()

        await utils.getDetailsForBuilds(self.master, buildset, builds)  # type: ignore[arg-type]

        self.assertEqual(queries, [(('builders',), [('builderid', 'eq', [80, 81])])])
        self.assertEqual(
            [build['builder']['name'] for build in builds], ['Builder1', 'Builder1', 'Builder2']
        )

    async def test_getDetailsForBuild(self) -> None:
        await self.setupDb()
        build = await self.master.data.get(("builds", 21))
        await utils.getDetailsForBuild(
            self.master,  # type: ignore[arg-type]
            build,
            want_properties=False,
            want_steps=False,
            want_previous_build=False,
            want_logs=False,
        )

        self.assertEqual(build['parentbuild'], None)
        self.assertEqual(build['parentbuilder'], None)

    async def test_getDetailsForBuildWithParent(self) -> None:
        await self.setupDb()
        build = await self.master.data.get(("builds", 22))
        await utils.getDetailsForBuild(
            self.master,  # type: ignore[arg-type]
            build,
            want_properties=False,
            want_steps=False,
            want_previous_build=False,
            want_logs=False,
        )

        self.assertEqual(build['parentbuild']['buildid'], 21)
        self.assertEqual(build['parentbuilder']['name'], "Builder1")

    async def test_getDetailsForBuildsetWithLogs(self) -> None:
        await self.setupDb()
        res = await utils.getDetailsForBuildset(
            self.master,  # type: ignore[arg-type]
            98,
            want_properties=True,
            want_steps=True,
            want_previous_build=True,
            want_logs=True,
            want_logs_content=True,
        )

        build1 = sort_builds(res['builds'])[0]
        self.assertEqual(
            build1['steps'][0]['logs'][0]['content']['content'], self.LOGCONTENT + "\n"
        )
        self.assertEqual(
            build1['steps'][0]['logs'][0]['url'],
            'http://localhost:8080/#/builders/80/builds/2/steps/29/logs/stdio',
        )

    async def test_get_details_for_builds_fetches_only_missing_builders(self) -> None:
        await self.setupDb()
        buildset = await self.master.data.get(('buildsets', 97))
        builds = [await self.master.data.get(('builds', _id)) for _id in (18, 19, 22)]
        builds[2]['builder'] = {'builderid': 81, 'name': 'prefetched'}

        with patch.object(self.master.data, 'get', wraps=self.master.data.get) as data_get:
            await utils.getDetailsForBuilds(self.master, buildset, builds)  # type: ignore[arg-type]

        self.assertEqual(
            [
                (c.args[0], [(f.field, f.op, f.values) for f in c.kwargs['filters']])
                for c in data_get.call_args_list
            ],
            [(('builders',), [('builderid', 'eq', [80])])],
        )
        self.assertEqual(
            [build['builder']['name'] for build in builds], ['Builder1', 'Builder1', 'prefetched']
        )

    @parameterized.expand([
        ('properties', 'properties'),
        ('steps', 'steps'),
        ('logs', 'logs'),
        ('log_contents', 'contents'),
    ])
    async def test_get_details_for_buildset_propagates_fetch_error(
        self, name: str, failing_endpoint: str
    ) -> None:
        await self.setupDb()
        data_get = self.master.data.get

        def failing_get(path: tuple[Any, ...], *args: Any, **kwargs: Any) -> defer.Deferred[Any]:
            if path[-1] == failing_endpoint:
                return defer.fail(RuntimeError('db error'))
            return data_get(path, *args, **kwargs)

        with patch.object(self.master.data, 'get', side_effect=failing_get):
            with self.assertRaises(RuntimeError):
                await utils.getDetailsForBuildset(
                    self.master,  # type: ignore[arg-type]
                    98,
                    want_properties=True,
                    want_logs_content=True,
                )

    async def test_get_details_for_buildset_limits_parallel_fetches(self) -> None:
        await self.setupDb()
        data_get = self.master.data.get
        queued: list[tuple[defer.Deferred[Any], Callable[[], defer.Deferred[Any]]]] = []
        # the buildset and its build requests are fetched once, outside the limiter
        unlimited_paths = {('buildsets', 98), ('buildrequests',), ('builds',), ('builders',)}

        def queued_get(path: tuple[Any, ...], *args: Any, **kwargs: Any) -> defer.Deferred[Any]:
            d: defer.Deferred[Any] = defer.Deferred()
            if path in unlimited_paths:
                data_get(path, *args, **kwargs).chainDeferred(d)  # type: ignore[unused-awaitable]
            else:
                queued.append((d, lambda: data_get(path, *args, **kwargs)))
            return d

        with patch.object(utils, 'REPORT_DETAIL_FETCH_CONCURRENCY', 1):
            with patch.object(self.master.data, 'get', side_effect=queued_get):
                details = utils.getDetailsForBuildset(
                    self.master,  # type: ignore[arg-type]
                    98,
                    want_properties=True,
                    want_previous_build=True,
                    want_logs_content=True,
                )
                max_in_flight = 0
                while queued:
                    max_in_flight = max(max_in_flight, len(queued))
                    d, get = queued.pop(0)
                    _ = get().chainDeferred(d)
                res = await details

        self.assertEqual(max_in_flight, 1)
        first_build = min(res['builds'], key=lambda build: build['buildid'])
        self.assertIn('content', first_build['steps'][0]['logs'][0])

    async def test_get_details_for_buildset_limits_each_call_separately(self) -> None:
        await self.setupDb()
        data_get = self.master.data.get
        queued: list[tuple[defer.Deferred[Any], Callable[[], defer.Deferred[Any]]]] = []
        unlimited_paths = {('buildsets', 98), ('buildrequests',), ('builds',), ('builders',)}

        def queued_get(path: tuple[Any, ...], *args: Any, **kwargs: Any) -> defer.Deferred[Any]:
            d: defer.Deferred[Any] = defer.Deferred()
            if path in unlimited_paths:
                data_get(path, *args, **kwargs).chainDeferred(d)  # type: ignore[unused-awaitable]
            else:
                queued.append((d, lambda: data_get(path, *args, **kwargs)))
            return d

        with patch.object(utils, 'REPORT_DETAIL_FETCH_CONCURRENCY', 1):
            with patch.object(self.master.data, 'get', side_effect=queued_get):
                details = [
                    utils.getDetailsForBuildset(self.master, 98, want_logs_content=True)  # type: ignore[arg-type]
                    for _ in range(2)
                ]
                # one held fetch per call: a call doesn't wait for another call's slots
                self.assertEqual(len(queued), 2)
                while queued:
                    d, get = queued.pop(0)
                    _ = get().chainDeferred(d)
                await defer.gatherResults(details, consumeErrors=True)

    async def test_get_details_for_buildset_all(self) -> None:
        await self.setupDb()
        self.maxDiff = None
        res = await utils.getDetailsForBuildset(
            self.master,  # type: ignore[arg-type]
            98,
            want_properties=True,
            want_steps=True,
            want_previous_build=True,
            want_logs=True,
            want_logs_content=True,
        )

        res['builds'] = sort_builds(res['builds'])

        self.assertEqual(
            res,
            {
                'builds': [
                    {
                        'builder': {
                            'builderid': 80,
                            'description': None,
                            'description_format': None,
                            'description_html': None,
                            'projectid': None,
                            'masterids': [],
                            'name': 'Builder1',
                            'tags': [],
                        },
                        'builderid': 80,
                        'buildid': 20,
                        'buildrequestid': 11,
                        'buildset': {
                            'bsid': 98,
                            'complete': False,
                            'complete_at': None,
                            'external_idstring': 'extid',
                            'rebuilt_buildid': None,
                            'parent_buildid': None,
                            'parent_relationship': None,
                            'reason': 'testReason1',
                            'results': 0,
                            'sourcestamps': [
                                {
                                    'branch': 'master',
                                    'codebase': '',
                                    'created_at': datetime.datetime(
                                        1972, 11, 5, 18, 7, 14, tzinfo=tzutc()
                                    ),
                                    'patch': None,
                                    'project': 'proj',
                                    'repository': 'repo',
                                    'revision': 'rev-234',
                                    'ssid': 234,
                                }
                            ],
                            'submitted_at': 12345678,
                        },
                        'complete': True,
                        'complete_at': datetime.datetime(2011, 5, 1, 15, 3, 43, tzinfo=tzutc()),
                        "locks_duration_s": 0,
                        'masterid': 92,
                        'number': 2,
                        'prev_build': {
                            'builderid': 80,
                            'buildid': 18,
                            'buildrequestid': 9,
                            'complete': True,
                            'complete_at': datetime.datetime(2011, 5, 1, 15, 3, 43, tzinfo=tzutc()),
                            "locks_duration_s": 0,
                            'masterid': 92,
                            'number': 0,
                            'properties': {},
                            'results': 2,
                            'started_at': datetime.datetime(2011, 5, 1, 15, 3, 42, tzinfo=tzutc()),
                            'state_string': 'test',
                            'workerid': 13,
                        },
                        'properties': {
                            'owner': ('him', 'fakedb'),
                            'reason': ('because', 'fakedb'),
                            'workername': ('wrk', 'fakedb'),
                        },
                        'results': 0,
                        'started_at': datetime.datetime(2011, 5, 1, 15, 3, 42, tzinfo=tzutc()),
                        'state_string': 'test',
                        'steps': [
                            {
                                'buildid': 20,
                                'complete': False,
                                'complete_at': None,
                                'hidden': False,
                                "locks_acquired_at": None,
                                'logs': [
                                    {
                                        'complete': False,
                                        'content': {
                                            'content': 'line zero\nline 1\n',
                                            'firstline': 0,
                                            'logid': 80,
                                        },
                                        'logid': 80,
                                        'name': 'stdio',
                                        'num_lines': 2,
                                        'slug': 'stdio',
                                        'stepid': 120,
                                        'stepname': 'step1',
                                        'type': 's',
                                        'url': 'http://localhost:8080/#/builders/80/builds/2/steps/29/logs/stdio',
                                        'url_raw': 'http://localhost:8080/api/v2/logs/80/raw',
                                        'url_raw_inline': 'http://localhost:8080/api/v2/logs/80/raw_inline',
                                    }
                                ],
                                'name': 'step1',
                                'number': 29,
                                'results': None,
                                'started_at': datetime.datetime(
                                    2011, 5, 1, 15, 3, 42, tzinfo=tzutc()
                                ),
                                'state_string': '',
                                'stepid': 120,
                                'urls': [],
                            },
                            {
                                'buildid': 20,
                                'complete': False,
                                'complete_at': None,
                                'hidden': False,
                                "locks_acquired_at": None,
                                'logs': [],
                                'name': 'step2',
                                'number': 30,
                                'results': None,
                                'started_at': datetime.datetime(
                                    2011, 5, 1, 15, 3, 42, tzinfo=tzutc()
                                ),
                                'state_string': '',
                                'stepid': 220,
                                'urls': [],
                            },
                        ],
                        'url': 'http://localhost:8080/#/builders/80/builds/2',
                        'workerid': 13,
                    },
                    {
                        'builder': {
                            'builderid': 80,
                            'description': None,
                            'description_format': None,
                            'description_html': None,
                            'projectid': None,
                            'masterids': [],
                            'name': 'Builder1',
                            'tags': [],
                        },
                        'builderid': 80,
                        'buildid': 21,
                        'buildrequestid': 12,
                        'buildset': {
                            'bsid': 98,
                            'complete': False,
                            'complete_at': None,
                            'external_idstring': 'extid',
                            'rebuilt_buildid': None,
                            'parent_buildid': None,
                            'parent_relationship': None,
                            'reason': 'testReason1',
                            'results': 0,
                            'sourcestamps': [
                                {
                                    'branch': 'master',
                                    'codebase': '',
                                    'created_at': datetime.datetime(
                                        1972, 11, 5, 18, 7, 14, tzinfo=tzutc()
                                    ),
                                    'patch': None,
                                    'project': 'proj',
                                    'repository': 'repo',
                                    'revision': 'rev-234',
                                    'ssid': 234,
                                }
                            ],
                            'submitted_at': 12345678,
                        },
                        'complete': True,
                        'complete_at': datetime.datetime(2011, 5, 1, 15, 3, 43, tzinfo=tzutc()),
                        "locks_duration_s": 0,
                        'masterid': 92,
                        'number': 3,
                        'prev_build': {
                            'builderid': 80,
                            'buildid': 20,
                            'buildrequestid': 11,
                            'complete': True,
                            'complete_at': datetime.datetime(2011, 5, 1, 15, 3, 43, tzinfo=tzutc()),
                            "locks_duration_s": 0,
                            'masterid': 92,
                            'number': 2,
                            'properties': {},
                            'results': 0,
                            'started_at': datetime.datetime(2011, 5, 1, 15, 3, 42, tzinfo=tzutc()),
                            'state_string': 'test',
                            'workerid': 13,
                        },
                        'properties': {
                            'owner': ('him', 'fakedb'),
                            'reason': ('because', 'fakedb'),
                            'workername': ('wrk', 'fakedb'),
                        },
                        'results': 0,
                        'started_at': datetime.datetime(2011, 5, 1, 15, 3, 42, tzinfo=tzutc()),
                        'state_string': 'test',
                        'steps': [
                            {
                                'buildid': 21,
                                'complete': False,
                                'complete_at': None,
                                'hidden': False,
                                "locks_acquired_at": None,
                                'logs': [
                                    {
                                        'complete': False,
                                        'content': {
                                            'content': 'line zero\nline 1\n',
                                            'firstline': 0,
                                            'logid': 81,
                                        },
                                        'logid': 81,
                                        'name': 'stdio',
                                        'num_lines': 2,
                                        'slug': 'stdio',
                                        'stepid': 121,
                                        'stepname': 'step1',
                                        'type': 's',
                                        'url': 'http://localhost:8080/#/builders/80/builds/3/steps/29/logs/stdio',
                                        'url_raw': 'http://localhost:8080/api/v2/logs/81/raw',
                                        'url_raw_inline': 'http://localhost:8080/api/v2/logs/81/raw_inline',
                                    }
                                ],
                                'name': 'step1',
                                'number': 29,
                                'results': None,
                                'started_at': datetime.datetime(
                                    2011, 5, 1, 15, 3, 42, tzinfo=tzutc()
                                ),
                                'state_string': '',
                                'stepid': 121,
                                'urls': [],
                            },
                            {
                                'buildid': 21,
                                'complete': False,
                                'complete_at': None,
                                'hidden': False,
                                "locks_acquired_at": None,
                                'logs': [],
                                'name': 'step2',
                                'number': 30,
                                'results': None,
                                'started_at': datetime.datetime(
                                    2011, 5, 1, 15, 3, 42, tzinfo=tzutc()
                                ),
                                'state_string': '',
                                'stepid': 221,
                                'urls': [],
                            },
                        ],
                        'url': 'http://localhost:8080/#/builders/80/builds/3',
                        'workerid': 13,
                    },
                ],
                'buildset': {
                    'bsid': 98,
                    'complete': False,
                    'complete_at': None,
                    'external_idstring': 'extid',
                    'rebuilt_buildid': None,
                    'parent_buildid': None,
                    'parent_relationship': None,
                    'reason': 'testReason1',
                    'results': 0,
                    'sourcestamps': [
                        {
                            'branch': 'master',
                            'codebase': '',
                            'created_at': datetime.datetime(1972, 11, 5, 18, 7, 14, tzinfo=tzutc()),
                            'patch': None,
                            'project': 'proj',
                            'repository': 'repo',
                            'revision': 'rev-234',
                            'ssid': 234,
                        }
                    ],
                    'submitted_at': 12345678,
                },
            },
        )

    async def test_getResponsibleUsers(self) -> None:
        await self.setupDb()
        res = await utils.getResponsibleUsersForSourceStamp(self.master, 234)  # type: ignore[arg-type]
        self.assertEqual(res, ["me@foo"])

    async def test_getResponsibleUsersFromPatch(self) -> None:
        await self.setupDb()
        res = await utils.getResponsibleUsersForSourceStamp(self.master, 235)  # type: ignore[arg-type]
        self.assertEqual(res, ["him@foo"])

    async def test_getResponsibleUsersForBuild(self) -> None:
        await self.setupDb()
        res = await utils.getResponsibleUsersForBuild(self.master, 20)  # type: ignore[arg-type]
        self.assertEqual(sorted(res), sorted(["me@foo", "him"]))

    async def test_getResponsibleUsersForBuildWithBadOwner(self) -> None:
        self.setUpLogging()
        await self.setupDb()
        await self.master.db.insert_test_data([
            fakedb.BuildProperty(buildid=20, name="owner", value=["him"]),
        ])
        res = await utils.getResponsibleUsersForBuild(self.master, 20)  # type: ignore[arg-type]
        self.assertLogged("Please report a bug")
        self.assertEqual(sorted(res), sorted(["me@foo", "him"]))

    async def test_getResponsibleUsersForBuildWithOwners(self) -> None:
        await self.setupDb()
        await self.master.db.insert_test_data([
            fakedb.BuildProperty(buildid=20, name="owners", value=["him", "her"]),
        ])
        res = await utils.getResponsibleUsersForBuild(self.master, 20)  # type: ignore[arg-type]
        self.assertEqual(sorted(res), sorted(["me@foo", "him", "her"]))

    async def test_get_responsible_users_for_buildset_with_owner(self) -> None:
        await self.setupDb()

        await self.master.db.insert_test_data([
            fakedb.BuildsetProperty(
                buildsetid=98,
                property_name="owner",
                property_value='["buildset_owner", "fakedb"]',
            ),
        ])

        res = await utils.get_responsible_users_for_buildset(self.master, 98)  # type: ignore[arg-type]
        self.assertEqual(sorted(res), sorted(["buildset_owner"]))

    async def test_get_responsible_users_for_buildset_no_owner(self) -> None:
        await self.setupDb()
        res = await utils.get_responsible_users_for_buildset(self.master, 99)  # type: ignore[arg-type]
        self.assertEqual(sorted(res), sorted([]))

    async def insert_previous_build_candidates(self, builds: list[tuple[int, int | None]]) -> None:
        await self.master.db.insert_test_data([
            fakedb.Master(id=92),
            fakedb.Worker(id=13, name='wrk'),
            fakedb.Buildset(id=97, results=SUCCESS),
            fakedb.Builder(id=82, name='Builder3'),
            fakedb.Builder(id=83, name='Builder4'),
            fakedb.BuildRequest(id=9, buildsetid=97, builderid=82),
            # build from other builder
            fakedb.Build(
                id=99,
                number=9,
                builderid=83,
                buildrequestid=9,
                workerid=13,
                masterid=92,
                results=SUCCESS,
                complete_at=1,
            ),
            *(
                fakedb.Build(
                    id=100 + number,
                    number=number,
                    builderid=82,
                    buildrequestid=9,
                    workerid=13,
                    masterid=92,
                    results=results,
                    complete_at=None if results is None else 1,
                )
                for number, results in builds
            ),
        ])

    @parameterized.expand([
        ('immediately_previous', [(1, FAILURE), (2, SUCCESS), (3, SUCCESS)], 2),
        ('skips_retry', [(1, FAILURE), (2, RETRY), (3, SUCCESS)], 1),
        ('skips_unfinished', [(1, FAILURE), (2, None), (3, SUCCESS)], 1),
        ('ignores_later_builds', [(1, FAILURE), (2, SUCCESS), (3, SUCCESS), (4, FAILURE)], 2),
        ('none_before', [(2, RETRY), (3, SUCCESS)], None),
    ])
    async def test_getPreviousBuild(
        self, name: str, builds: list[tuple[int, int | None]], expected_number: int | None
    ) -> None:
        await self.insert_previous_build_candidates(builds)
        build = await self.master.data.get(("builds", 103))

        prev_build = await utils.getPreviousBuild(self.master, build)  # type: ignore[arg-type]

        self.assertEqual(
            prev_build and (prev_build['builderid'], prev_build['number']),
            expected_number and (82, expected_number),
        )


class TestURLUtils(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)

    def test_UrlForBuild(self) -> None:
        self.assertEqual(
            utils.getURLForBuild(self.master, 1, 3),  # type: ignore[arg-type]
            'http://localhost:8080/#/builders/1/builds/3',
        )
