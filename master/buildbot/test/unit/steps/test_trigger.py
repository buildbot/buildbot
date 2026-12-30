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
from typing import Optional
from unittest.mock import Mock

from parameterized import parameterized
from twisted.internet import defer
from twisted.internet import error
from twisted.internet import reactor
from twisted.python import failure
from twisted.trial import unittest
from zope.interface import implementer

from buildbot import config
from buildbot import interfaces
from buildbot import locks
from buildbot.process import properties
from buildbot.process.results import CANCELLED
from buildbot.process.results import EXCEPTION
from buildbot.process.results import FAILURE
from buildbot.process.results import SUCCESS
from buildbot.steps import trigger
from buildbot.test import fakedb
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.steps import TestBuildStepMixin
from buildbot.test.util.interfaces import InterfaceTests

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType

    _TriggeredWith = tuple[bool, Optional[list[dict[str, Any]]], dict[str, tuple[Any, str]]]


@implementer(interfaces.ITriggerableScheduler)
class FakeTriggerable:
    name = ''
    triggered_with: _TriggeredWith | None = None
    result = SUCCESS
    bsid = 1
    brids: dict[int, int] = {}
    exception = False
    never_finish = False
    complete_events_after_results = False
    # when set, returned as is by trigger(), and the results never fire
    ids_deferred: defer.Deferred[tuple[int, dict[int, int]]] | None = None
    master: Any = None

    def __init__(self, name: str) -> None:
        self.name = name

    async def _send_complete_events(self, brids: list[int]) -> None:
        self.master.mq.verifyMessages = False
        for brid in brids:
            self.master.mq.callConsumer(
                ('buildrequests', str(brid), 'complete'), {'buildrequestid': brid}
            )
        await self.master.mq.wait_consumed()

    async def _finish(self, resultsDeferred: defer.Deferred[tuple[int, dict[int, int]]]) -> None:
        # Like the real scheduler, mark the buildrequests complete (which is what
        # Trigger._add_results waits for) before the buildset results fire.
        brids = list(self.brids.values())
        await self.master.db.buildrequests.completeBuildRequests(brids, self.result)
        if self.complete_events_after_results:
            # the buildset results fire before the 'complete' events are consumed
            resultsDeferred.callback((self.result, self.brids))
            await self._send_complete_events(brids)
            return
        await self._send_complete_events(brids)
        resultsDeferred.callback((self.result, self.brids))

    def trigger(
        self,
        waited_for: bool,
        sourcestamps: list[dict[str, Any]] | None = None,
        set_props: properties.Properties | None = None,
        parent_buildid: int | None = None,
        parent_relationship: str | None = None,
        priority: int | None = None,
    ) -> tuple[
        defer.Deferred[tuple[int, dict[int, int]]], defer.Deferred[tuple[int, dict[int, int]]]
    ]:
        assert set_props is not None
        self.triggered_with = (waited_for, sourcestamps, set_props.properties)
        if self.ids_deferred is not None:
            return (self.ids_deferred, defer.Deferred())
        idsDeferred: defer.Deferred[tuple[int, dict[int, int]]] = defer.Deferred()
        idsDeferred.callback((self.bsid, self.brids))
        resultsDeferred: defer.Deferred[tuple[int, dict[int, int]]] = defer.Deferred()
        if not self.never_finish:
            if self.exception:
                reactor.callLater(0, resultsDeferred.errback, RuntimeError('oh noes'))  # type: ignore[attr-defined]
            elif waited_for:
                reactor.callLater(  # type: ignore[attr-defined]
                    0, lambda: defer.ensureDeferred(self._finish(resultsDeferred))
                )
            else:
                reactor.callLater(0, resultsDeferred.callback, (self.result, self.brids))  # type: ignore[attr-defined]
        return (idsDeferred, resultsDeferred)


class TriggerableInterfaceTest(InterfaceTests, unittest.TestCase):
    def test_interface(self) -> None:
        self.assertInterfacesImplemented(FakeTriggerable)


class FakeSourceStamp:
    def __init__(self, **kwargs: Any) -> None:
        self.__dict__.update(kwargs)

    def asDict(self, includePatch: bool = True) -> dict[str, Any]:
        return self.__dict__.copy()


class FakeSchedulerManager:
    pass


# Magic numbers that relate brid to other build settings
def BRID_TO_BSID(brid: int) -> int:
    return brid + 2000


def BRID_TO_BID(brid: int) -> int:
    return brid + 3000


def BRID_TO_BUILD_NUMBER(brid: int) -> int:
    return brid + 4000


class TestTrigger(TestBuildStepMixin, TestReactorMixin, unittest.TestCase):
    def setUp(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.setup_test_reactor()
        return self.setup_test_build_step()

    @defer.inlineCallbacks
    def setup_step(  # type: ignore[override]
        self,
        step: trigger.Trigger,
        sourcestampsInBuild: list[FakeSourceStamp] | None = None,
        gotRevisionsInBuild: dict[str, int] | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> InlineCallbacksType[None]:
        sourcestamps = sourcestampsInBuild or []
        got_revisions = gotRevisionsInBuild or {}

        yield super().setup_step(step, *args, **kwargs)

        # This step reaches deeply into a number of parts of Buildbot.  That
        # should be fixed!

        # set up a buildmaster that knows about two fake schedulers, a and b
        m = self.master
        self.build.builder.botmaster = m.botmaster
        self.build.conn = object()  # type: ignore[attr-defined]
        m.config.buildbotURL = "baseurl/"
        m.scheduler_manager = FakeSchedulerManager()

        self.scheduler_a = a = FakeTriggerable(name='a')
        self.scheduler_b = b = FakeTriggerable(name='b')
        self.scheduler_c = c = FakeTriggerable(name='c')
        m.scheduler_manager.namedServices = {"a": a, "b": b, "c": c}
        a.master = b.master = c.master = m

        a.brids = {77: 11}
        b.brids = {78: 22}
        c.brids = {79: 33, 80: 44}

        def make_fake_br(brid: int, builderid: int) -> fakedb.BuildRequest:
            return fakedb.BuildRequest(id=brid, buildsetid=BRID_TO_BSID(brid), builderid=builderid)

        def make_fake_build(brid: int, builderid: int) -> fakedb.Build:
            return fakedb.Build(
                buildrequestid=brid,
                id=BRID_TO_BID(brid),
                number=BRID_TO_BUILD_NUMBER(brid),
                masterid=9,
                workerid=13,
                builderid=builderid,
            )

        yield m.db.insert_test_data([
            fakedb.Builder(id=77, name='A'),
            fakedb.Builder(id=78, name='B'),
            fakedb.Builder(id=79, name='C1'),
            fakedb.Builder(id=80, name='C2'),
            fakedb.Master(id=9),
            fakedb.Buildset(id=2022),
            fakedb.Buildset(id=2011),
            fakedb.Buildset(id=2033),
            fakedb.Worker(id=13, name="some:worker"),
            make_fake_br(11, 77),
            make_fake_br(22, 78),
            fakedb.BuildRequest(id=33, buildsetid=2033, builderid=79),
            fakedb.BuildRequest(id=44, buildsetid=2033, builderid=80),
            make_fake_build(11, builderid=77),
            make_fake_build(22, builderid=78),
            make_fake_build(33, builderid=79),
            # builderid is 79 on purpose, changed, from the one of the buildrequest
            # to test the case of the virtual
            make_fake_build(44, builderid=79),
        ])

        def getAllSourceStamps() -> list[FakeSourceStamp]:
            return sourcestamps

        self.build.getAllSourceStamps = getAllSourceStamps  # type: ignore[method-assign]

        def getAllGotRevisions() -> dict[str, int]:
            return got_revisions

        self.get_nth_step(0).getAllGotRevisions = getAllGotRevisions  # type: ignore[attr-defined]

        self.exp_a_trigger: _TriggeredWith | None = None
        self.exp_b_trigger: _TriggeredWith | None = None
        self.exp_c_trigger: _TriggeredWith | None = None
        self.exp_added_urls: list[tuple[str, str]] = []

    @defer.inlineCallbacks
    def run_step(self, results_dict: dict[int, int] | None = None) -> InlineCallbacksType[None]:
        if results_dict is None:
            results_dict = {}
        if self.get_nth_step(0).waitForFinish:  # type: ignore[attr-defined]
            for i in [11, 22, 33, 44]:
                yield self.master.db.builds.finishBuild(
                    BRID_TO_BID(i), results_dict.get(i, SUCCESS)
                )
        d = super().run_step()
        # the build doesn't finish until after a callLater, so this has the
        # effect of checking whether the deferred has been fired already;
        if self.get_nth_step(0).waitForFinish:  # type: ignore[attr-defined]
            self.assertFalse(d.called)
        else:
            self.assertTrue(d.called)

        yield d
        self.assertEqual(self.scheduler_a.triggered_with, self.exp_a_trigger)
        self.assertEqual(self.scheduler_b.triggered_with, self.exp_b_trigger)
        self.assertEqual(self.scheduler_c.triggered_with, self.exp_c_trigger)

        # check the URLs
        step_data = yield self.master.data.get(('steps', self.get_nth_step(0).stepid))
        step_urls = [(url['name'], url['url']) for url in step_data['urls']]
        self.assertEqual(step_urls, sorted(self.exp_added_urls))

        # pause run_step's completion until after any other callLater's are done
        d = defer.Deferred()
        reactor.callLater(0, d.callback, None)  # type: ignore[attr-defined]
        yield d

    def expectTriggeredWith(
        self,
        a: _TriggeredWith | None = None,
        b: _TriggeredWith | None = None,
        c: _TriggeredWith | None = None,
    ) -> None:
        self.exp_a_trigger = a
        if a is not None:
            self.expectTriggeredLinks('a_br')
        self.exp_b_trigger = b
        if b is not None:
            self.expectTriggeredLinks('b_br')
        self.exp_c_trigger = c
        if c is not None:
            self.expectTriggeredLinks('c_br')

    def expectTriggeredLinks(self, *args: str) -> None:
        if 'a_br' in args:
            self.exp_added_urls.append(('a #11', 'baseurl/#/buildrequests/11'))
        if 'b_br' in args:
            self.exp_added_urls.append(('b #22', 'baseurl/#/buildrequests/22'))
        if 'c_br' in args:
            self.exp_added_urls.append(('c #33', 'baseurl/#/buildrequests/33'))
            self.exp_added_urls.append(('c #44', 'baseurl/#/buildrequests/44'))
        if 'a' in args:
            self.exp_added_urls.append(('success: A #4011', 'baseurl/#/builders/77/builds/4011'))
        if 'b' in args:
            self.exp_added_urls.append(('success: B #4022', 'baseurl/#/builders/78/builds/4022'))
        if 'afailed' in args:
            self.exp_added_urls.append(('failure: A #4011', 'baseurl/#/builders/77/builds/4011'))
        if 'c' in args:
            self.exp_added_urls.append(('success: C1 #4033', 'baseurl/#/builders/79/builds/4033'))
            self.exp_added_urls.append(('success: C1 #4044', 'baseurl/#/builders/79/builds/4044'))

    # tests
    def test_no_schedulerNames(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger()

    def test_unimportantSchedulerNames_not_in_schedulerNames(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(schedulerNames=['a'], unimportantSchedulerNames=['b'])

    def test_unimportantSchedulerNames_not_in_schedulerNames_but_rendered(self) -> None:
        # should not raise
        trigger.Trigger(
            schedulerNames=[properties.Interpolate('a')],  # type: ignore[list-item]
            unimportantSchedulerNames=['b'],
        )

    def test_sourceStamp_and_updateSourceStamp(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(schedulerNames=['c'], sourceStamp={"x": 1}, updateSourceStamp=True)

    def test_sourceStamps_and_updateSourceStamp(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(
                schedulerNames=['c'], sourceStamps=[{"x": 1}, {"x": 2}], updateSourceStamp=True
            )

    def test_updateSourceStamp_and_alwaysUseLatest(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(schedulerNames=['c'], updateSourceStamp=True, alwaysUseLatest=True)

    def test_sourceStamp_and_alwaysUseLatest(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(schedulerNames=['c'], sourceStamp={"x": 1}, alwaysUseLatest=True)

    def test_sourceStamps_and_alwaysUseLatest(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            trigger.Trigger(
                schedulerNames=['c'], sourceStamps=[{"x": 1}, {"x": 2}], alwaysUseLatest=True
            )

    @defer.inlineCallbacks
    def test_simple(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a'], sourceStamp={}))
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        self.expectTriggeredWith(a=(False, [], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_simple_failure(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a']))
        self.scheduler_a.result = FAILURE
        # not waitForFinish, so trigger step succeeds even though the build
        # didn't fail
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        self.expectTriggeredWith(a=(False, [], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_simple_exception(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a']))
        self.scheduler_a.exception = True
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        self.expectTriggeredWith(a=(False, [], {}))
        yield self.run_step()

        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)

    @defer.inlineCallbacks
    def test_bogus_scheduler(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a', 'x']))
        # bogus scheduler is an exception, not a failure (don't blame the patch)
        self.expect_outcome(result=EXCEPTION)
        self.expectTriggeredWith(a=None)  # a is not triggered!
        yield self.run_step()
        self.flushLoggedErrors(ValueError)

    @defer.inlineCallbacks
    def test_updateSourceStamp(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=True),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
            gotRevisionsInBuild={'': 23456},
        )
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        self.expectTriggeredWith(
            a=(False, [{'codebase': '', 'repository': 'x', 'revision': 23456}], {})
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_updateSourceStamp_no_got_revision(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=True),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(
            a=(
                False,
                # uses old revision
                [{'codebase': '', 'repository': 'x', 'revision': 11111}],
                {},
            )
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_not_updateSourceStamp(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=False),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
            gotRevisionsInBuild={'': 23456},
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(
            a=(False, [{'codebase': '', 'repository': 'x', 'revision': 11111}], {})
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_updateSourceStamp_multiple_repositories(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=True),
            sourcestampsInBuild=[
                FakeSourceStamp(codebase='cb1', revision='12345'),
                FakeSourceStamp(codebase='cb2', revision='12345'),
            ],
            gotRevisionsInBuild={'cb1': 23456, 'cb2': 34567},
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(
            a=(
                False,
                [{'codebase': 'cb1', 'revision': 23456}, {'codebase': 'cb2', 'revision': 34567}],
                {},
            )
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_updateSourceStamp_prop_false(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=properties.Property('usess')),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
            gotRevisionsInBuild={'': 23456},
        )
        self.build.setProperty('usess', False, 'me')
        self.expect_outcome(result=SUCCESS)
        # didn't use got_revision
        self.expectTriggeredWith(
            a=(False, [{'codebase': '', 'repository': 'x', 'revision': 11111}], {})
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_updateSourceStamp_prop_true(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], updateSourceStamp=properties.Property('usess')),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
            gotRevisionsInBuild={'': 23456},
        )
        self.build.setProperty('usess', True, 'me')
        self.expect_outcome(result=SUCCESS)
        # didn't use got_revision
        self.expectTriggeredWith(
            a=(False, [{'codebase': '', 'repository': 'x', 'revision': 23456}], {})
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_alwaysUseLatest(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['b'], alwaysUseLatest=True),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
        )
        self.expect_outcome(result=SUCCESS)
        # Do not pass setid
        self.expectTriggeredWith(b=(False, [], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_alwaysUseLatest_prop_false(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['b'], alwaysUseLatest=properties.Property('aul')),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
        )
        self.build.setProperty('aul', False, 'me')
        self.expect_outcome(result=SUCCESS)
        # didn't use latest
        self.expectTriggeredWith(
            b=(False, [{'codebase': '', 'repository': 'x', 'revision': 11111}], {})
        )
        yield self.run_step()

    @defer.inlineCallbacks
    def test_alwaysUseLatest_prop_true(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['b'], alwaysUseLatest=properties.Property('aul')),
            sourcestampsInBuild=[FakeSourceStamp(codebase='', repository='x', revision=11111)],
        )
        self.build.setProperty('aul', True, 'me')
        self.expect_outcome(result=SUCCESS)
        # didn't use latest
        self.expectTriggeredWith(b=(False, [], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_sourceStamp(self) -> InlineCallbacksType[None]:
        ss = {"revision": 9876, "branch": 'dev'}
        yield self.setup_step(trigger.Trigger(schedulerNames=['b'], sourceStamp=ss))
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [ss], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_set_of_sourceStamps(self) -> InlineCallbacksType[None]:
        ss1 = {"codebase": 'cb1', "repository": 'r1', "revision": 9876, "branch": 'dev'}
        ss2 = {"codebase": 'cb2', "repository": 'r2', "revision": 5432, "branch": 'dev'}
        yield self.setup_step(trigger.Trigger(schedulerNames=['b'], sourceStamps=[ss1, ss2]))
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [ss1, ss2], {}))
        yield self.run_step()

    async def test_sourceStamps_sorted_by_codebase(self) -> None:
        ss1, ss2, ss3 = ({'codebase': f'cb{i}', 'revision': i} for i in (1, 2, 3))
        await self.setup_step(trigger.Trigger(schedulerNames=['b'], sourceStamps=[ss2, ss3, ss1]))
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [ss1, ss2, ss3], {}))
        await self.run_step()

    async def test_build_sourcestamps_sorted_by_codebase(self) -> None:
        ss1, ss2, ss3 = ({'codebase': f'cb{i}', 'revision': i} for i in (1, 2, 3))
        await self.setup_step(
            trigger.Trigger(schedulerNames=['b']),
            sourcestampsInBuild=[FakeSourceStamp(**ss) for ss in (ss2, ss3, ss1)],
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [ss1, ss2, ss3], {}))
        await self.run_step()

    async def test_sourceStamps_duplicate_codebase(self) -> None:
        await self.setup_step(
            trigger.Trigger(
                schedulerNames=['b'],
                sourceStamps=[
                    {'codebase': 'cb1', 'revision': 1},
                    {'codebase': 'cb1', 'revision': 2},
                ],
            )
        )
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.assertEqual(len(self.flushLoggedErrors(AssertionError)), 1)

    @defer.inlineCallbacks
    def test_set_of_sourceStamps_override_build(self) -> InlineCallbacksType[None]:
        ss1 = {"codebase": 'cb1', "repository": 'r1', "revision": 9876, "branch": 'dev'}
        ss2 = {"codebase": 'cb2', "repository": 'r2', "revision": 5432, "branch": 'dev'}
        ss3 = FakeSourceStamp(codebase='cb3', repository='r3', revision=1234, branch='dev')
        ss4 = FakeSourceStamp(codebase='cb4', repository='r4', revision=2345, branch='dev')
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['b'], sourceStamps=[ss1, ss2]),
            sourcestampsInBuild=[ss3, ss4],
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [ss1, ss2], {}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_sourceStamp_prop(self) -> InlineCallbacksType[None]:
        ss = {"revision": properties.Property('rev'), "branch": 'dev'}
        yield self.setup_step(trigger.Trigger(schedulerNames=['b'], sourceStamp=ss))
        self.build.setProperty('rev', 602, 'me')
        expected_ss = {"revision": 602, "branch": 'dev'}
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(b=(False, [expected_ss], {}))
        yield self.run_step()

    async def test_waitForFinish_false_trigger_exception(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b']))
        self.scheduler_a.ids_deferred = defer.fail(RuntimeError('oh noes'))
        self.expect_outcome(result=EXCEPTION, state_string='triggered b')
        self.expectTriggeredWith(b=(False, [], {}))
        self.exp_a_trigger = (False, [], {})
        await self.run_step()
        self.assertIn('err.text', self.get_nth_step(0).logs)

    async def test_waitForFinish_false_adds_build_urls_on_complete(self) -> None:
        # the child completes after the step has finished
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=False))
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        self.expectTriggeredWith(a=(False, [], {}))
        await self.run_step()

        await self.master.db.builds.finishBuild(BRID_TO_BID(11), SUCCESS)
        await self.master.db.buildrequests.completeBuildRequests([11], SUCCESS)
        # FakeMQ.produce does not deliver; callConsumer wakes waitUntilEvent.
        self.master.mq.verifyMessages = False
        self.master.mq.callConsumer(('buildrequests', '11', 'complete'), {'buildrequestid': 11})
        await self.master.mq.wait_consumed()
        self.reactor.advance(1)

        step_data = await self.master.data.get(('steps', self.get_nth_step(0).stepid))
        step_urls = [(url['name'], url['url']) for url in step_data['urls']]
        self.assertIn(
            ('success: A #4011', 'baseurl/#/builders/77/builds/4011'),
            step_urls,
        )
        self.assertEqual(step_data['state_string'], 'triggered a')

    @defer.inlineCallbacks
    def test_waitForFinish(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b, 2 successes')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('a', 'b')
        yield self.run_step()

    async def test_waitForFinish_waits_for_build_urls(self) -> None:
        # the buildset results may fire before the buildrequest 'complete' events are
        # consumed; the step must still wait for the build URLs before finishing
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        self.scheduler_a.complete_events_after_results = True
        self.scheduler_b.complete_events_after_results = True
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b, 2 successes')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('a', 'b')
        await self.run_step()

    @defer.inlineCallbacks
    def test_waitForFinish_failure(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        self.scheduler_a.result = FAILURE
        self.expect_outcome(result=FAILURE)
        self.expectTriggeredWith(a=(True, [], {}))
        self.expectTriggeredLinks('afailed')
        yield self.run_step(results_dict={11: FAILURE})

    @defer.inlineCallbacks
    def test_waitForFinish_split_failure(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        self.scheduler_a.result = FAILURE
        self.scheduler_b.result = SUCCESS
        self.expect_outcome(result=FAILURE, state_string='triggered a, b, 1 success, 1 failure')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('afailed', 'b')
        yield self.run_step(results_dict={11: FAILURE})

    @defer.inlineCallbacks
    def test_waitForFinish_exception(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        self.get_nth_step(0).addCompleteLog = Mock()  # type: ignore[method-assign]
        self.scheduler_b.exception = True
        self.expect_outcome(result=EXCEPTION, state_string='triggered a, b, 1 success')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('a')  # b doesn't return a brid
        yield self.run_step()
        self.assertEqual(len(self.get_nth_step(0).addCompleteLog.call_args_list), 1)  # type: ignore[attr-defined]

    async def test_waitForFinish_trigger_exception(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        self.scheduler_a.ids_deferred = defer.fail(RuntimeError('oh noes'))
        self.expect_outcome(result=EXCEPTION, state_string='triggered b, 1 success')
        self.expectTriggeredWith(b=(True, [], {}))
        self.exp_a_trigger = (True, [], {})
        self.expectTriggeredLinks('b')
        await self.run_step()
        self.assertIn('err.text', self.get_nth_step(0).logs)

    async def test_waitForFinish_build_url_exception(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        step = self.get_nth_step(0)
        step.addLogWithFailure = Mock(  # type: ignore[method-assign]
            return_value=defer.succeed(None)
        )
        error = RuntimeError('oh noes')
        self.patch(trigger, 'getURLForBuild', Mock(side_effect=error))
        self.expect_outcome(result=EXCEPTION, state_string='triggered a, 1 success')
        self.expectTriggeredWith(a=(True, [], {}))
        await self.run_step()
        step.addLogWithFailure.assert_called_once()
        self.assertIs(step.addLogWithFailure.call_args.args[0].value, error)

    @defer.inlineCallbacks
    def test_virtual_builder(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['c'], waitForFinish=True))
        self.expect_outcome(result=SUCCESS, state_string='triggered c, 2 successes')
        self.expectTriggeredWith(c=(True, [], {}))
        self.expectTriggeredLinks('c')
        yield self.run_step()

    @defer.inlineCallbacks
    def test_set_properties(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a'], set_properties={"x": 1, "y": 2})
        )
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(a=(False, [], {"x": (1, 'Trigger'), "y": (2, 'Trigger')}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_set_properties_prop(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(
                schedulerNames=['a'], set_properties={"x": properties.Property('X'), "y": 2}
            )
        )
        self.build.setProperty('X', 'xxx', 'here')
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(a=(False, [], {"x": ('xxx', 'Trigger'), "y": (2, 'Trigger')}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_copy_properties(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a'], copy_properties=['a', 'b']))
        self.build.setProperty('a', 'A', 'AA')
        self.build.setProperty('b', 'B', 'BB')
        self.build.setProperty('c', 'C', 'CC')
        self.expect_outcome(result=SUCCESS)
        self.expectTriggeredWith(a=(False, [], {"a": ('A', 'Trigger'), "b": ('B', 'Trigger')}))
        yield self.run_step()

    @defer.inlineCallbacks
    def test_waitForFinish_interrupt(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))

        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        # the triggered build still completes, so its URL is attached afterwards
        self.expectTriggeredLinks('a')
        d = self.run_step()

        # interrupt before the callLater representing the Triggerable
        # schedulers completes
        _ = self.get_nth_step(0).interrupt(failure.Failure(RuntimeError('oh noes')))

        yield d

    @defer.inlineCallbacks
    def test_waitForFinish_interrupt_no_connection(self) -> InlineCallbacksType[None]:
        yield self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))

        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        self.scheduler_a.never_finish = True
        d = self.run_step()

        # interrupt before the callLater representing the Triggerable
        # schedulers completes
        self.build.conn = None  # type: ignore[attr-defined]
        _ = self.get_nth_step(0).interrupt(failure.Failure(RuntimeError('oh noes')))

        yield d

    async def test_waitForFinish_no_connection_cancels_all_schedulers(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        control = Mock()
        self.patch(self.master.data, 'control', control)
        self.scheduler_a.never_finish = True
        self.scheduler_b.never_finish = True
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        d = self.run_step()

        self.build.conn = None  # type: ignore[attr-defined]
        _ = self.get_nth_step(0).interrupt(failure.Failure(error.ConnectionLost()))

        await d
        self.assertEqual(
            [call.args[2] for call in control.call_args_list],
            [('buildrequests', 11), ('buildrequests', 22)],
        )

    async def test_waitForFinish_no_connection_still_adds_build_urls(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        results_fired: defer.Deferred[None] = defer.Deferred()
        send_complete_events = self.scheduler_a._send_complete_events

        async def hold_complete_events(brids: list[int]) -> None:
            results_fired.callback(None)

        self.patch(self.scheduler_a, '_send_complete_events', hold_complete_events)
        self.scheduler_a.complete_events_after_results = True
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        d = self.run_step()

        await results_fired
        self.build.conn = None  # type: ignore[attr-defined]
        _ = self.get_nth_step(0).interrupt(failure.Failure(error.ConnectionLost()))
        await d

        await send_complete_events([11])
        self.reactor.advance(1)
        step_data = await self.master.data.get(('steps', self.get_nth_step(0).stepid))
        self.assertIn(
            ('success: A #4011', 'baseurl/#/builders/77/builds/4011'),
            [(url['name'], url['url']) for url in step_data['urls']],
        )

    async def test_waitForFinish_interrupt_then_no_connection(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        self.scheduler_a.never_finish = True
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        d = self.run_step()

        step = self.get_nth_step(0)
        _ = step.interrupt('stopped by user')
        self.assertFalse(d.called)
        self.build.conn = None  # type: ignore[attr-defined]
        _ = step.interrupt(failure.Failure(error.ConnectionLost()))

        await d

    async def test_interrupt_before_run(self) -> None:
        do_step: defer.Deferred[bool] = defer.Deferred()
        await self.setup_step(
            trigger.Trigger(schedulerNames=['a'], waitForFinish=True, doStepIf=lambda _: do_step)
        )
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        d = self.run_step()

        _ = self.get_nth_step(0).interrupt('stopped by user')
        do_step.callback(True)

        await d

    async def test_interrupt_waiting_for_lock(self) -> None:
        access = locks.MasterLock('lock').access('exclusive')
        await self.setup_step(
            trigger.Trigger(schedulerNames=['a'], waitForFinish=True, locks=[access])
        )
        step = self.get_nth_step(0)
        await step._setup_locks()
        real_lock, real_access = step._locks_to_acquire[0]
        real_lock.claim(self, real_access)
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        d = self.run_step()

        _ = step.interrupt('stopped by user')

        await d

    async def test_interrupt_during_getSchedulersAndProperties(self) -> None:
        schedulers: defer.Deferred[list[dict[str, Any]]] = defer.Deferred()

        class DynamicTrigger(trigger.Trigger):
            def getSchedulersAndProperties(self) -> Any:
                return schedulers

        await self.setup_step(DynamicTrigger(schedulerNames=['a'], waitForFinish=True))
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        d = self.run_step()

        _ = self.get_nth_step(0).interrupt('stopped by user')
        schedulers.callback([{'sched_name': 'a', 'props_to_set': {}, 'unimportant': False}])

        await d

    async def test_interrupt_while_triggering_cancels_new_buildrequests(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        control = Mock()
        self.patch(self.master.data, 'control', control)
        ids: defer.Deferred[tuple[int, dict[int, int]]] = defer.Deferred()
        self.scheduler_a.ids_deferred = ids
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        d = self.run_step()

        _ = self.get_nth_step(0).interrupt('stopped by user')
        control.assert_not_called()
        ids.callback((self.scheduler_a.bsid, self.scheduler_a.brids))

        await d
        control.assert_called_once_with(
            'cancel', {'reason': 'parent build was interrupted'}, ('buildrequests', 11)
        )

    async def test_no_connection_while_triggering_last_scheduler(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        ids: defer.Deferred[tuple[int, dict[int, int]]] = defer.Deferred()
        self.scheduler_a.ids_deferred = ids
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}))
        d = self.run_step()

        self.build.conn = None  # type: ignore[attr-defined]
        _ = self.get_nth_step(0).interrupt(failure.Failure(error.ConnectionLost()))
        ids.callback((self.scheduler_a.bsid, self.scheduler_a.brids))

        # the builds never finish, so the step must not wait for them
        await d

    async def test_interrupt_while_triggering_logs_later_errors(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['a', 'b'], waitForFinish=True))
        log = Mock()
        self.patch(trigger, 'log', log)
        self.scheduler_a.exception = True
        ids: defer.Deferred[tuple[int, dict[int, int]]] = defer.Deferred()
        self.scheduler_b.ids_deferred = ids
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        d = self.run_step()

        _ = self.get_nth_step(0).interrupt('stopped by user')
        ids.callback((self.scheduler_b.bsid, self.scheduler_b.brids))

        await d
        log.err.assert_called_once()

    async def test_waitForFinish_counts_builds_as_they_finish(self) -> None:
        await self.setup_step(trigger.Trigger(schedulerNames=['c'], waitForFinish=True))
        self.scheduler_c.never_finish = True
        self.expect_outcome(result=CANCELLED, state_string='interrupted')
        self.expectTriggeredWith(c=(True, [], {}))
        self.exp_added_urls.append(('success: C1 #4033', 'baseurl/#/builders/79/builds/4033'))
        d = self.run_step()

        await self.scheduler_c._send_complete_events([33])
        self.reactor.advance(1)
        step_data = await self.master.data.get(('steps', self.get_nth_step(0).stepid))
        self.assertEqual(step_data['state_string'], 'triggered c, 1 success')

        self.build.conn = None  # type: ignore[attr-defined]
        _ = self.get_nth_step(0).interrupt(failure.Failure(error.ConnectionLost()))
        await d

    @defer.inlineCallbacks
    def test_getSchedulersAndProperties_back_comp(self) -> InlineCallbacksType[None]:
        class DynamicTrigger(trigger.Trigger):
            def getSchedulersAndProperties(self) -> Any:
                return [("a", {}, False), ("b", {}, True)]

        yield self.setup_step(DynamicTrigger(schedulerNames=['a', 'b']))
        self.scheduler_a.result = SUCCESS
        self.scheduler_b.result = FAILURE
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b')
        self.expectTriggeredWith(a=(False, [], {}), b=(False, [], {}))
        yield self.run_step()

    async def test_getSchedulersAndProperties_unimportant_is_optional(self) -> None:
        class DynamicTrigger(trigger.Trigger):
            def getSchedulersAndProperties(self) -> Any:
                return [{'sched_name': 'a', 'props_to_set': {}}]

        await self.setup_step(DynamicTrigger(schedulerNames=['a'], waitForFinish=True))
        self.scheduler_a.result = FAILURE
        self.expect_outcome(result=FAILURE, state_string='triggered a, 1 failure')
        self.expectTriggeredWith(a=(True, [], {}))
        self.expectTriggeredLinks('afailed')
        await self.run_step(results_dict={11: FAILURE})

    @defer.inlineCallbacks
    def test_unimportantSchedulerNames(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a', 'b'], unimportantSchedulerNames=['b'])
        )
        self.scheduler_a.result = SUCCESS
        self.scheduler_b.result = FAILURE
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b')
        self.expectTriggeredWith(a=(False, [], {}), b=(False, [], {}))
        yield self.run_step()

    async def test_waitForFinish_results_without_brids(self) -> None:
        # NightlyTriggerable triggers no buildrequest and only gives a result
        await self.setup_step(trigger.Trigger(schedulerNames=['a'], waitForFinish=True))
        results: defer.Deferred[int] = defer.Deferred()
        reactor.callLater(0, results.callback, SUCCESS)  # type: ignore[attr-defined]
        self.patch(
            self.scheduler_a, 'trigger', lambda **kwargs: (defer.succeed((None, {})), results)
        )
        self.expect_outcome(result=SUCCESS, state_string='triggered a')
        await self.run_step()

    @parameterized.expand([
        ('important', [], (FAILURE, {}), FAILURE),
        ('unimportant_result_only', ['a'], FAILURE, SUCCESS),
    ])
    async def test_waitForFinish_failure_without_brids(
        self,
        _: str,
        unimportant: list[str],
        scheduler_results: int | tuple[int, dict[int, int]],
        expected: int,
    ) -> None:
        await self.setup_step(
            trigger.Trigger(
                schedulerNames=['a'], unimportantSchedulerNames=unimportant, waitForFinish=True
            )
        )
        results: defer.Deferred[int | tuple[int, dict[int, int]]] = defer.Deferred()
        reactor.callLater(0, results.callback, scheduler_results)  # type: ignore[attr-defined]
        self.patch(
            self.scheduler_a, 'trigger', lambda **kwargs: (defer.succeed((None, {})), results)
        )
        self.expect_outcome(result=expected, state_string='triggered a')
        await self.run_step()

    async def test_unimportantSchedulerNames_waitForFinish_failure(self) -> None:
        await self.setup_step(
            trigger.Trigger(
                schedulerNames=['a', 'b'], unimportantSchedulerNames=['a'], waitForFinish=True
            )
        )
        self.scheduler_a.result = FAILURE
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b, 1 success, 1 failure')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('afailed', 'b')
        await self.run_step(results_dict={11: FAILURE})

    async def test_unimportantSchedulerNames_waitForFinish_exception(self) -> None:
        await self.setup_step(
            trigger.Trigger(
                schedulerNames=['a', 'b'], unimportantSchedulerNames=['b'], waitForFinish=True
            )
        )
        self.scheduler_b.exception = True
        self.expect_outcome(result=SUCCESS, state_string='triggered a, b, 1 success')
        self.expectTriggeredWith(a=(True, [], {}), b=(True, [], {}))
        self.expectTriggeredLinks('a')
        await self.run_step()
        self.assertIn('err.text', self.get_nth_step(0).logs)

    @parameterized.expand([
        ('waitForFinish', True, SUCCESS, 'triggered a, 1 success'),
        ('no_waitForFinish', False, EXCEPTION, 'triggered a'),
    ])
    async def test_unimportantSchedulerNames_trigger_exception(
        self, _: str, wait_for_finish: bool, expected: int, state_string: str
    ) -> None:
        await self.setup_step(
            trigger.Trigger(
                schedulerNames=['a', 'b'],
                unimportantSchedulerNames=['b'],
                waitForFinish=wait_for_finish,
            )
        )
        self.scheduler_b.ids_deferred = defer.fail(RuntimeError('oh noes'))
        self.expect_outcome(result=expected, state_string=state_string)
        self.expectTriggeredWith(a=(wait_for_finish, [], {}))
        self.exp_b_trigger = (wait_for_finish, [], {})
        if wait_for_finish:
            self.expectTriggeredLinks('a')
        await self.run_step()
        self.assertIn('err.text', self.get_nth_step(0).logs)

    @defer.inlineCallbacks
    def test_unimportantSchedulerNames_with_more_brids_for_bsid(self) -> InlineCallbacksType[None]:
        yield self.setup_step(
            trigger.Trigger(schedulerNames=['a', 'c'], unimportantSchedulerNames=['c'])
        )
        self.scheduler_a.result = SUCCESS
        self.scheduler_c.result = FAILURE
        self.expect_outcome(result=SUCCESS, state_string='triggered a, c')
        self.expectTriggeredWith(a=(False, [], {}), c=(False, [], {}))
        yield self.run_step()
