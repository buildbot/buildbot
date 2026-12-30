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

from twisted.trial import unittest

from buildbot import config
from buildbot.process.results import FAILURE
from buildbot.process.results import SUCCESS
from buildbot.process.results import WARNINGS
from buildbot.schedulers import base
from buildbot.schedulers import dependent
from buildbot.test import fakedb
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.state import StateTestMixin

SUBMITTED_AT_TIME = 111111111
COMPLETE_AT_TIME = 222222222
OBJECTID = 33
SCHEDULERID = 133
UPSTREAM_NAME = 'uppy'


class Dependent(scheduler.SchedulerMixin, TestReactorMixin, StateTestMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    async def makeScheduler(
        self, upstream: base.ReconfigurableBaseScheduler | None = None
    ) -> dependent.Dependent:
        # build a fake upstream scheduler
        class Upstream(base.ReconfigurableBaseScheduler):
            def __init__(self, name: str) -> None:
                super().__init__(name=name, builderNames=['a'])

        if not upstream:
            upstream = Upstream(UPSTREAM_NAME)

        sched = dependent.Dependent(name='n', builderNames=['b'], upstream=upstream)
        await self.attachScheduler(
            sched, OBJECTID, SCHEDULERID, overrideBuildsetMethods=True, createBuilderDB=True
        )

        return sched

    async def assertBuildsetSubscriptions(self, bsids: list[int] | None = None) -> None:
        await self.assert_state(OBJECTID, upstream_bsids=bsids)

    # tests

    # NOTE: these tests take advantage of the fact that all of the fake
    # scheduler operations are synchronous, and thus do not return a Deferred.
    # The Deferred from trigger() is completely processed before this test
    # method returns.

    async def test_constructor_string_arg(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            await self.makeScheduler(upstream='foo')  # type: ignore[arg-type]

    async def test_activate(self) -> None:
        sched = await self.makeScheduler()
        await self.master.startService()

        self.assertEqual(
            sorted([q.filter for q in sched.master.mq.qrefs]),
            [
                (
                    'buildsets',
                    None,
                    'complete',
                ),
                (
                    'buildsets',
                    None,
                    'new',
                ),
                ('schedulers', '133', 'updated'),
            ],
        )

        await sched.deactivate()

        self.assertEqual(
            [q.filter for q in sched.master.mq.qrefs], [('schedulers', '133', 'updated')]
        )

    def sendBuildsetMessage(
        self, scheduler_name: str | None = None, results: int = -1, complete: bool = False
    ) -> None:
        """Call callConsumer with a buildset message.  Most of the values here
        are hard-coded to correspond to those in do_test."""
        msg = {
            "bsid": 44,
            "sourcestamps": [],  # blah blah blah
            "submitted_at": SUBMITTED_AT_TIME,
            "complete": complete,
            "complete_at": COMPLETE_AT_TIME if complete else None,
            "external_idstring": None,
            "reason": 'Because',
            "results": results if complete else -1,
            "parent_buildid": None,
            "parent_relationship": None,
        }
        if not complete:
            msg['scheduler'] = scheduler_name
        self.master.mq.callConsumer(('buildsets', '44', 'complete' if complete else 'new'), msg)

    async def do_test(
        self, scheduler_name: str, expect_subscription: bool, results: int, expect_buildset: bool
    ) -> None:
        """Test the dependent scheduler by faking a buildset and subsequent
        completion from an upstream scheduler.

        @param scheduler_name: upstream scheduler's name
        @param expect_subscription: whether to expect the dependent to
            subscribe to the buildset
        @param results: results of the upstream scheduler's buildset
        @param expect_buidlset: whether to expect the dependent to generate
            a new buildset in response
        """

        await self.master.db.insert_test_data([
            fakedb.ObjectState(objectid=OBJECTID, name='upstream_bsids', value_json='[]'),
            fakedb.Object(id=OBJECTID),
        ])

        await self.makeScheduler()
        await self.master.startService()

        # announce a buildset with a matching name..
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(
                id=93,
                revision='555',
                branch='master',
                project='proj',
                repository='repo',
                codebase='cb',
            ),
            fakedb.Buildset(
                id=44,
                submitted_at=SUBMITTED_AT_TIME,
                complete=False,
                complete_at=None,
                external_idstring=None,
                reason='Because',
                results=-1,
            ),
            fakedb.BuildsetSourceStamp(buildsetid=44, sourcestampid=93),
        ])
        self.sendBuildsetMessage(scheduler_name=scheduler_name, complete=False)
        await self.master.mq._deferwaiter.wait()

        # check whether scheduler is subscribed to that buildset
        if expect_subscription:
            await self.assertBuildsetSubscriptions([44])
        else:
            await self.assertBuildsetSubscriptions([])

        # pretend that the buildset is finished
        await self.master.db.buildsets.completeBuildset(bsid=44, results=results)
        self.sendBuildsetMessage(results=results, complete=True)

        # and check whether a buildset was added in response
        if expect_buildset:
            self.assertEqual(
                self.addBuildsetCalls,
                [
                    (
                        'addBuildsetForSourceStamps',
                        {
                            "builderNames": None,  # defaults
                            "external_idstring": None,
                            "properties": None,
                            "reason": 'downstream',
                            "sourcestamps": [93],
                        },
                    ),
                ],
            )
        else:
            self.assertEqual(self.addBuildsetCalls, [])

    async def test_related_buildset_SUCCESS(self) -> None:
        await self.do_test(UPSTREAM_NAME, True, SUCCESS, True)

    async def test_related_buildset_WARNINGS(self) -> None:
        await self.do_test(UPSTREAM_NAME, True, WARNINGS, True)

    async def test_related_buildset_FAILURE(self) -> None:
        await self.do_test(UPSTREAM_NAME, True, FAILURE, False)

    async def test_unrelated_buildset(self) -> None:
        await self.do_test('unrelated', False, SUCCESS, False)

    async def test_getUpstreamBuildsets_missing(self) -> None:
        sched = await self.makeScheduler()

        # insert some state, with more bsids than exist
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=1234),
            fakedb.Buildset(id=11),
            fakedb.Buildset(id=13),
            fakedb.BuildsetSourceStamp(buildsetid=13, sourcestampid=1234),
            fakedb.Object(id=OBJECTID),
            fakedb.ObjectState(objectid=OBJECTID, name='upstream_bsids', value_json='[11,12,13]'),
        ])

        # check return value (missing 12)
        self.assertEqual(
            await sched._getUpstreamBuildsets(),
            [(11, [], False, -1), (13, [1234], False, -1)],
        )

        # and check that it wrote the correct value back to the state
        await self.assert_state(OBJECTID, upstream_bsids=[11, 13])

    async def test_enabled_callback(self) -> None:
        sched = await self.makeScheduler()
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)

    async def test_disabled_activate(self) -> None:
        sched = await self.makeScheduler()
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.activate()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def test_disabled_deactivate(self) -> None:
        sched = await self.makeScheduler()
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, False)
        r = await sched.deactivate()  # type: ignore[func-returns-value]
        self.assertEqual(r, None)

    async def test_disabled_reconfig(self) -> None:
        sched = await self.makeScheduler()
        await self.master.startService()
        self.assertTrue(sched.active)
        await sched._enabledCallback(None, {'enabled': False})  # type: ignore[arg-type]

        await sched.reconfigServiceWithSibling(
            dependent.Dependent(
                name='n', builderNames=['c'], upstream=sched._config_kwargs['upstream']
            )
        )
        self.assertEqual(sched.enabled, False)
        filters = [q.filter for q in sched.master.mq.qrefs]
        self.assertNotIn(('buildsets', None, 'new'), filters)
        self.assertNotIn(('buildsets', None, 'complete'), filters)
