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
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot import config
from buildbot.changes import changes
from buildbot.changes import filter
from buildbot.process import properties
from buildbot.process.properties import Interpolate
from buildbot.schedulers import base
from buildbot.test import fakedb
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.config import ConfigErrorsMixin
from buildbot.test.util.warnings import assertProducesWarnings
from buildbot.warnings import DeprecatedApiWarning


class TestReconfigurableBaseScheduler(
    scheduler.SchedulerMixin, ConfigErrorsMixin, TestReactorMixin, unittest.TestCase
):
    OBJECTID = 19
    SCHEDULERID = 9
    exp_bsid_brids = (123, {'b': 456})

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

        async def stop_master() -> None:
            if self.master.running:
                await self.master.stopService()

        self.addCleanup(stop_master)

    async def makeScheduler(
        self,
        name: str = 'testsched',
        builderNames: Any = None,
        properties: dict[str, Any] | None = None,
        codebases: dict[str, dict[str, str]] | list[str] | None = None,
    ) -> base.ReconfigurableBaseScheduler:
        if builderNames is None:
            builderNames = ['a', 'b']
        if properties is None:
            properties = {}
        if codebases is None:
            codebases = {'': {}}

        if isinstance(builderNames, list):
            dbBuilder = []
            builderid = 0
            for builderName in builderNames:
                if isinstance(builderName, str):
                    builderid += 1
                    dbBuilder.append(fakedb.Builder(id=builderid, name=builderName))

            await self.master.db.insert_test_data(dbBuilder)

        sched = await self.attachScheduler(
            base.ReconfigurableBaseScheduler(
                name=name, builderNames=builderNames, properties=properties, codebases=codebases
            ),
            self.OBJECTID,
            self.SCHEDULERID,
        )
        self.master.data.updates.addBuildset = mock.Mock(  # type: ignore[method-assign]
            name='data.addBuildset',
            side_effect=lambda *args, **kwargs: defer.succeed(self.exp_bsid_brids),
        )

        return sched

    # tests

    async def test_constructor_builderNames(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            await self.makeScheduler(builderNames='xxx')

    async def test_constructor_builderNames_unicode(self) -> None:
        await self.makeScheduler(builderNames=['a'])

    async def test_constructor_builderNames_renderable(self) -> None:
        @properties.renderer
        def names(props: properties.Properties) -> list[str] | None:
            return ['a']

        await self.makeScheduler(builderNames=names)

    async def test_integer_builderNames(self) -> None:
        with self.assertRaisesConfigError(
            "builderNames argument to a scheduler must be a list of Builder names"
        ):
            await self.makeScheduler(builderNames=1234)

    async def test_listofints_builderNames(self) -> None:
        with self.assertRaisesConfigError(
            "builderNames argument to a scheduler must be a list of Builder names"
        ):
            await self.makeScheduler(builderNames=[1234])

    async def test_listofmixed_builderNames(self) -> None:
        with self.assertRaisesConfigError(
            "builderNames argument to a scheduler must be a list of Builder names"
        ):
            await self.makeScheduler(builderNames=['test', 1234])

    async def test_constructor_codebases_valid(self) -> None:
        codebases = {"codebase1": {"repository": "", "branch": "", "revision": ""}}
        await self.makeScheduler(codebases=codebases)

    async def test_constructor_codebases_valid_list(self) -> None:
        codebases = ['codebase1']
        await self.makeScheduler(codebases=codebases)

    async def test_constructor_codebases_invalid(self) -> None:
        # scheduler only accepts codebases with at least repository set
        codebases = {"codebase1": {"dictionary": "", "that": "", "fails": ""}}
        with self.assertRaises(config.ConfigErrors):
            await self.makeScheduler(codebases=codebases)

    async def test_getCodebaseDict(self) -> None:
        sched = await self.makeScheduler(codebases={'lib': {'repository': 'librepo'}})
        await self.master.startService()
        cbd = await sched.getCodebaseDict('lib')
        self.assertEqual(cbd, {'repository': 'librepo'})

    async def test_getCodebaseDict_constructedFromList(self) -> None:
        sched = await self.makeScheduler(codebases=['lib', 'lib2'])
        await self.master.startService()
        cbd = await sched.getCodebaseDict('lib')
        self.assertEqual(cbd, {})

    async def test_getCodebaseDict_not_found(self) -> None:
        sched = await self.makeScheduler(codebases={'lib': {'repository': 'librepo'}})
        await self.master.startService()
        with self.assertRaises(KeyError):
            await sched.getCodebaseDict('app')

    async def test_listBuilderNames(self) -> None:
        sched = await self.makeScheduler(builderNames=['x', 'y'])
        await self.master.startService()
        self.assertEqual(sched.listBuilderNames(), ['x', 'y'])

    async def test_startConsumingChanges_fileIsImportant_check(self) -> None:
        sched = await self.makeScheduler()
        try:
            await sched.startConsumingChanges(fileIsImportant="maybe")  # type: ignore[arg-type]
        except AssertionError:
            pass
        else:
            self.fail("didn't assert")

    async def test_enabled_callback(self) -> None:
        sched = await self.makeScheduler()
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)

    async def do_test_change_consumption(
        self,
        kwargs: dict[str, Any],
        expected_result: bool | None,
        change_kwargs: dict[str, Any] | None = None,
    ) -> None:
        if change_kwargs is None:
            change_kwargs = {}

        # (expected_result should be True (important), False (unimportant), or
        # None (ignore the change))
        sched = await self.makeScheduler()
        await sched.startService()
        self.addCleanup(sched.stopService)

        # set up a change message, a changedict, a change, and convince
        # getChange and fromChdict to convert one to the other
        msg = {"changeid": 12934}

        chdict = {"changeid": 12934, "is_chdict": True}

        def getChange(changeid: Any) -> Any:
            assert changeid == 12934
            return defer.succeed(chdict)

        self.master.db.changes.getChange = getChange  # type: ignore[assignment]

        change = self.makeFakeChange(**change_kwargs)
        change.number = 12934

        def fromChdict(cls: Any, master: Any, chdict: Any) -> Any:
            assert chdict['changeid'] == 12934 and chdict['is_chdict']
            return defer.succeed(change)

        self.patch(changes.Change, 'fromChdict', classmethod(fromChdict))

        change_received = [None]

        def gotChange(got_change: Any, got_important: Any) -> Any:
            # check that we got the expected change object
            self.assertIdentical(got_change, change)
            change_received[0] = got_important
            return defer.succeed(None)

        sched.gotChange = gotChange  # type: ignore[assignment, method-assign]

        await sched.startConsumingChanges(**kwargs)

        # check that it registered callbacks
        self.assertEqual(len(self.master.mq.qrefs), 2)

        qref = self.master.mq.qrefs[1]
        self.assertEqual(qref.filter, ('changes', None, 'new'))

        # invoke the callback with the change, and check the result
        qref.callback('change.12934.new', msg)
        self.assertEqual(change_received[0], expected_result)

    async def test_change_consumption_defaults(self) -> None:
        # all changes are important by default
        await self.do_test_change_consumption({}, True)

    async def test_change_consumption_fileIsImportant_True(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: True}, True)

    async def test_change_consumption_fileIsImportant_False(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: False}, False)

    async def test_change_consumption_fileIsImportant_exception(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: 1 / 0}, None)

        self.assertEqual(1, len(self.flushLoggedErrors(ZeroDivisionError)))

    async def test_change_consumption_change_filter_True(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: True
        await self.do_test_change_consumption({"change_filter": cf}, True)

    async def test_change_consumption_change_filter_False(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption({"change_filter": cf}, None)

    async def test_change_consumption_change_filter_gerrit_ref_updates(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_change_filter_gerrit_ref_updates_with_refs(
        self,
    ) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'refs/changes/123'},
        )

    async def test_change_consumption_change_filter_gerrit_filters_branch_new(
        self,
    ) -> None:
        cf = filter.ChangeFilter(branch='master')
        await self.do_test_change_consumption(
            {'change_filter': cf},
            True,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_change_filter_gerrit_filters_branch_new_not_match(
        self,
    ) -> None:
        cf = filter.ChangeFilter(branch='other')
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_fileIsImportant_False_onlyImportant(self) -> None:
        await self.do_test_change_consumption(
            {"fileIsImportant": lambda c: False, "onlyImportant": True}, None
        )

    async def test_change_consumption_fileIsImportant_True_onlyImportant(self) -> None:
        await self.do_test_change_consumption(
            {"fileIsImportant": lambda c: True, "onlyImportant": True}, True
        )

    async def test_activation(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])
        sched.activate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]
        sched.deactivate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]

        # set the schedulerid, and claim the scheduler on another master
        await self.setSchedulerToMaster(self.OTHER_MASTER_ID)

        await self.master.startService()
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 2)
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 5)
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 5)
        self.assertFalse(sched.activate.called)
        self.assertFalse(sched.deactivate.called)
        self.assertFalse(sched.isActive())
        # objectid is attached by the test helper
        self.assertEqual(sched.serviceid, self.SCHEDULERID)

        # clear that masterid
        await sched.stopService()
        await self.setSchedulerToMaster(None)
        await sched.startService()
        self.reactor.advance(sched.POLL_INTERVAL_SEC)
        self.assertTrue(sched.activate.called)
        self.assertFalse(sched.deactivate.called)
        self.assertTrue(sched.isActive())

        # stop the service and see that deactivate is called
        await self.master.stopService()
        self.assertTrue(sched.activate.called)
        self.assertTrue(sched.deactivate.called)
        self.assertFalse(sched.isActive())

    async def test_activation_claim_raises(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])

        # set the schedulerid, and claim the scheduler on another master
        await self.setSchedulerToMaster(self.OTHER_MASTER_ID)

        await sched.startService()
        self.assertFalse(sched.isActive())

    async def test_activation_activate_fails(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])

        def activate() -> None:
            raise RuntimeError('oh noes')

        sched.activate = activate  # type: ignore[assignment, method-assign]

        await self.master.startService()
        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))

    async def do_addBuildsetForSourceStampsWithDefaults(
        self,
        codebases: dict[str, dict[str, str]],
        sourcestamps: list[dict[str, Any]],
        exp_sourcestamps: list[dict[str, Any]],
    ) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'], codebases=codebases)
        await self.master.startService()

        bsid, brids = await sched.addBuildsetForSourceStampsWithDefaults(
            reason='power', sourcestamps=sourcestamps, waited_for=False
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        call = self.master.data.updates.addBuildset.mock_calls[0]  # type: ignore[attr-defined]

        def sourceStampKey(sourceStamp: dict[str, Any]) -> tuple[str, str]:
            repository = sourceStamp.get('repository', '')
            if repository is None:
                repository = ''
            branch = sourceStamp.get('branch', '') if not None else ''
            if branch is None:
                branch = ''
            return (repository, branch)

        self.assertEqual(
            sorted(call[2]['sourcestamps'], key=sourceStampKey),
            sorted(exp_sourcestamps, key=sourceStampKey),
        )

    async def test_addBuildsetForSourceStampsWithDefaults(self) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
        }
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
            {'codebase': 'cbB', 'revision': 'BB'},
        ]
        exp_sourcestamps = [
            {
                'repository': 'svn://B..',
                'branch': 'stable',
                'revision': 'BB',
                'codebase': 'cbB',
                'project': '',
            },
            {
                'repository': 'svn://A..',
                'branch': 'AA',
                'project': '',
                'revision': '13579',
                'codebase': 'cbA',
            },
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForSourceStampsWithDefaults_fill_in_codebases(self) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
        }
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
        ]
        exp_sourcestamps = [
            {
                'repository': 'svn://B..',
                'branch': 'stable',
                'revision': '24680',
                'codebase': 'cbB',
                'project': '',
            },
            {
                'repository': 'svn://A..',
                'branch': 'AA',
                'project': '',
                'revision': '13579',
                'codebase': 'cbA',
            },
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForSourceStampsWithDefaults_no_repository(self) -> None:
        exp_sourcestamps = [
            {'repository': '', 'branch': None, 'revision': None, 'codebase': '', 'project': ''},
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults({'': {}}, [], exp_sourcestamps)

    async def test_addBuildsetForSourceStamps_unknown_codbases(self) -> None:
        codebases: dict[str, dict[str, str]] = {}
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
            {'codebase': 'cbB', 'revision': 'BB'},
        ]
        exp_sourcestamps = [
            {'branch': None, 'revision': 'BB', 'codebase': 'cbB', 'project': '', 'repository': ''},
            {'branch': 'AA', 'revision': None, 'codebase': 'cbA', 'project': '', 'repository': ''},
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForChanges_one_change(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234),
            fakedb.Change(changeid=13, sourcestampid=234),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=False, changeids=[13]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='power',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_properties(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['c'])
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234),
            fakedb.Change(changeid=14, sourcestampid=234),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='downstream', waited_for=False, changeids=[14]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='downstream',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_properties_with_virtual_builders(
        self,
    ) -> None:
        sched = await self.makeScheduler(
            name='n',
            builderNames=['c'],
            properties={'virtual_builder_name': Interpolate("myproject-%(src::branch)s")},
        )
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234, branch='dev1', project="linux"),
            fakedb.Change(changeid=14, sourcestampid=234, branch="dev1"),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='downstream', waited_for=False, changeids=[14]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'virtual_builder_name': ("myproject-dev1", "Scheduler"),
                'scheduler': ('n', 'Scheduler'),
            },
            reason='downstream',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_multiple_changes_same_codebase(
        self,
    ) -> None:
        # This is a test for backwards compatibility
        # Changes from different repositories come together in one build
        sched = await self.makeScheduler(
            name='n', builderNames=['b', 'c'], codebases={'cb': {'repository': 'http://repo'}}
        )
        await self.master.startService()

        # No codebaseGenerator means all changes have codebase == ''
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=10),
            fakedb.SourceStamp(id=11),
            fakedb.SourceStamp(id=12),
            fakedb.Change(changeid=13, codebase='cb', sourcestampid=12),
            fakedb.Change(changeid=14, codebase='cb', sourcestampid=11),
            fakedb.Change(changeid=15, codebase='cb', sourcestampid=10),
        ])

        # note that the changeids are given out of order here; it should still
        # use the most recent
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=False, changeids=[14, 15, 13]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='power',
            scheduler='n',
            sourcestamps=[10],  # sourcestampid from greatest changeid
            priority=0,
        )

    async def test_addBuildsetForChanges_codebases_set_multiple_codebases(
        self,
    ) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
            'cbC': {"repository": 'svn://C..', "branch": 'stable', "revision": '12345'},
            'cbD': {"repository": 'svn://D..'},
        }
        # Scheduler gets codebases that can be used to create extra sourcestamps
        # for repositories that have no changes
        sched = await self.makeScheduler(name='n', builderNames=['b', 'c'], codebases=codebases)
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=912),
            fakedb.SourceStamp(id=913),
            fakedb.SourceStamp(id=914),
            fakedb.SourceStamp(id=915),
            fakedb.SourceStamp(id=916),
            fakedb.SourceStamp(id=917),
            fakedb.Change(changeid=12, codebase='cbA', sourcestampid=912),
            fakedb.Change(changeid=13, codebase='cbA', sourcestampid=913),
            fakedb.Change(changeid=14, codebase='cbA', sourcestampid=914),
            fakedb.Change(changeid=15, codebase='cbB', sourcestampid=915),
            fakedb.Change(changeid=16, codebase='cbB', sourcestampid=916),
            fakedb.Change(changeid=17, codebase='cbB', sourcestampid=917),
            # note: no changes for cbC or cbD
        ])

        # note that the changeids are given out of order here; it should still
        # use the most recent for each codebase
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=True, changeids=[14, 12, 17, 16, 13, 15]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)

        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=True,
            builderids=[1, 2],
            external_idstring=None,
            reason='power',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[
                914,
                917,
                {
                    "branch": 'stable',
                    "repository": 'svn://C..',
                    "codebase": 'cbC',
                    "project": '',
                    "revision": '12345',
                },
                {
                    "branch": None,
                    "repository": 'svn://D..',
                    "codebase": 'cbD',
                    "project": '',
                    "revision": None,
                },
            ],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        await self.master.startService()

        sourcestamps = [91, {'sourcestamp': True}]
        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=sourcestamps
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            reason='whynot',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[91, {'sourcestamp': True}],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_explicit_builderNames(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b', 'x', 'y'])
        await self.master.startService()

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot',
            waited_for=True,
            sourcestamps=[91, {'sourcestamp': True}],
            builderNames=['x', 'y'],
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=True,
            builderids=[2, 3],
            external_idstring=None,
            reason='whynot',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[91, {'sourcestamp': True}],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_properties(self) -> None:
        props = properties.Properties(xxx="yyy")
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        await self.master.startService()

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[91], properties=props
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={'xxx': ('yyy', 'TEST'), 'scheduler': ('n', 'Scheduler')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[91],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_combine_change_properties(self) -> None:
        sched = await self.makeScheduler()
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.ChangeProperty(
                changeid=25, property_name='color', property_value='["pink","Change"]'
            ),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={'scheduler': ('testsched', 'Scheduler'), 'color': ('pink', 'Change')},
            reason='whynot',
            scheduler='testsched',
            sourcestamps=[98],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_renderable_builderNames(self) -> None:
        @properties.renderer
        def names(props: properties.Properties) -> list[str] | None:
            if props.changes[0]['branch'] == 'stable':
                return ['c']
            elif props.changes[0]['branch'] == 'unstable':
                return ['a', 'b']
            return None

        sched = await self.makeScheduler(name='n', builderNames=names)
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.Builder(id=1, name='a'),
            fakedb.Builder(id=2, name='b'),
            fakedb.Builder(id=3, name='c'),
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.SourceStamp(id=99, branch='unstable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.Change(changeid=26, sourcestampid=99, branch='unstable'),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[3],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[98],
            priority=0,
        )

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='because', waited_for=False, sourcestamps=[99]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler')},
            reason='because',
            scheduler='n',
            sourcestamps=[99],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_list_of_renderable_builderNames(
        self,
    ) -> None:
        names = ['a', 'b', properties.Interpolate('%(prop:extra_builder)s')]
        sched = await self.makeScheduler(name='n', builderNames=names)
        await self.master.startService()

        await self.master.db.insert_test_data([
            fakedb.Builder(id=3, name='c'),
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.ChangeProperty(
                changeid=25, property_name='extra_builder', property_value='["c","Change"]'
            ),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2, 3],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler'), 'extra_builder': ('c', 'Change')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[98],
            priority=0,
        )

    async def test_signature_addBuildsetForChanges(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForChanges,  # Real
            self.fake_addBuildsetForChanges,  # Real
        )
        def addBuildsetForChanges(
            self: Any,
            waited_for: Any = False,
            reason: Any = '',
            external_idstring: Any = None,
            changeids: Any = None,
            builderNames: Any = None,
            properties: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass

    async def test_signature_addBuildsetForSourceStamps(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForSourceStamps,  # Real
            self.fake_addBuildsetForSourceStamps,  # Fake
        )
        def addBuildsetForSourceStamps(
            self: Any,
            waited_for: Any = False,
            sourcestamps: Any = None,
            reason: Any = '',
            external_idstring: Any = None,
            properties: Any = None,
            builderNames: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass

    async def test_signature_addBuildsetForSourceStampsWithDefaults(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForSourceStampsWithDefaults,  # Real
            self.fake_addBuildsetForSourceStampsWithDefaults,  # Fake
        )
        def addBuildsetForSourceStampsWithDefaults(
            self: Any,
            reason: Any,
            sourcestamps: Any = None,
            waited_for: Any = False,
            properties: Any = None,
            builderNames: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass


class BaseScheduler(scheduler.SchedulerMixin, TestReactorMixin, unittest.TestCase):
    OBJECTID = 19
    SCHEDULERID = 9
    exp_bsid_brids = (123, {'b': 456})

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        await self.setUpScheduler()

    async def makeScheduler(
        self,
        name: str = 'testsched',
        builderNames: Any = None,
        properties: dict[str, Any] | None = None,
        codebases: dict[str, dict[str, str]] | list[str] | None = None,
    ) -> base.BaseScheduler:
        if builderNames is None:
            builderNames = ['a', 'b']
        if properties is None:
            properties = {}
        if codebases is None:
            codebases = {'': {}}

        if isinstance(builderNames, list):
            dbBuilder = []
            builderid = 0
            for builderName in builderNames:
                if isinstance(builderName, str):
                    builderid += 1
                    dbBuilder.append(fakedb.Builder(id=builderid, name=builderName))

            await self.master.db.insert_test_data(dbBuilder)

        with assertProducesWarnings(
            DeprecatedApiWarning,
            message_pattern="",
        ):
            sched = base.BaseScheduler(
                name=name, builderNames=builderNames, properties=properties, codebases=codebases
            )
        sched = await self.attachScheduler(
            sched,
            self.OBJECTID,
            self.SCHEDULERID,
        )
        self.master.data.updates.addBuildset = mock.Mock(  # type: ignore[method-assign]
            name='data.addBuildset',
            side_effect=lambda *args, **kwargs: defer.succeed(self.exp_bsid_brids),
        )

        return sched

    # tests

    async def test_constructor_builderNames(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            await self.makeScheduler(builderNames='xxx')

    async def test_constructor_builderNames_unicode(self) -> None:
        await self.makeScheduler(builderNames=['a'])

    async def test_constructor_builderNames_renderable(self) -> None:
        @properties.renderer
        def names(props: properties.Properties) -> list[str] | None:
            return ['a']

        await self.makeScheduler(builderNames=names)

    async def test_constructor_codebases_valid(self) -> None:
        codebases = {"codebase1": {"repository": "", "branch": "", "revision": ""}}
        await self.makeScheduler(codebases=codebases)

    async def test_constructor_codebases_valid_list(self) -> None:
        codebases = ['codebase1']
        await self.makeScheduler(codebases=codebases)

    async def test_constructor_codebases_invalid(self) -> None:
        # scheduler only accepts codebases with at least repository set
        codebases = {"codebase1": {"dictionary": "", "that": "", "fails": ""}}
        with self.assertRaises(config.ConfigErrors):
            await self.makeScheduler(codebases=codebases)

    async def test_getCodebaseDict(self) -> None:
        sched = await self.makeScheduler(codebases={'lib': {'repository': 'librepo'}})
        cbd = await sched.getCodebaseDict('lib')
        self.assertEqual(cbd, {'repository': 'librepo'})

    async def test_getCodebaseDict_constructedFromList(self) -> None:
        sched = await self.makeScheduler(codebases=['lib', 'lib2'])
        cbd = await sched.getCodebaseDict('lib')
        self.assertEqual(cbd, {})

    async def test_getCodebaseDict_not_found(self) -> None:
        sched = await self.makeScheduler(codebases={'lib': {'repository': 'librepo'}})
        with self.assertRaises(KeyError):
            await sched.getCodebaseDict('app')

    async def test_listBuilderNames(self) -> None:
        sched = await self.makeScheduler(builderNames=['x', 'y'])
        self.assertEqual(sched.listBuilderNames(), ['x', 'y'])

    async def test_startConsumingChanges_fileIsImportant_check(self) -> None:
        sched = await self.makeScheduler()
        try:
            await sched.startConsumingChanges(fileIsImportant="maybe")  # type: ignore[arg-type]
        except AssertionError:
            pass
        else:
            self.fail("didn't assert")

    async def test_enabled_callback(self) -> None:
        sched = await self.makeScheduler()
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)
        expectedValue = not sched.enabled
        await sched._enabledCallback(None, {'enabled': not sched.enabled})  # type: ignore[arg-type]
        self.assertEqual(sched.enabled, expectedValue)

    async def do_test_change_consumption(
        self,
        kwargs: dict[str, Any],
        expected_result: bool | None,
        change_kwargs: dict[str, Any] | None = None,
    ) -> None:
        if change_kwargs is None:
            change_kwargs = {}

        # (expected_result should be True (important), False (unimportant), or
        # None (ignore the change))
        sched = await self.makeScheduler()
        await sched.startService()
        self.addCleanup(sched.stopService)

        # set up a change message, a changedict, a change, and convince
        # getChange and fromChdict to convert one to the other
        msg = {"changeid": 12934}

        chdict = {"changeid": 12934, "is_chdict": True}

        def getChange(changeid: Any) -> Any:
            assert changeid == 12934
            return defer.succeed(chdict)

        self.master.db.changes.getChange = getChange  # type: ignore[assignment]

        change = self.makeFakeChange(**change_kwargs)
        change.number = 12934

        def fromChdict(cls: Any, master: Any, chdict: Any) -> Any:
            assert chdict['changeid'] == 12934 and chdict['is_chdict']
            return defer.succeed(change)

        self.patch(changes.Change, 'fromChdict', classmethod(fromChdict))

        change_received = [None]

        def gotChange(got_change: Any, got_important: Any) -> Any:
            # check that we got the expected change object
            self.assertIdentical(got_change, change)
            change_received[0] = got_important
            return defer.succeed(None)

        sched.gotChange = gotChange  # type: ignore[assignment, method-assign]

        await sched.startConsumingChanges(**kwargs)

        # check that it registered callbacks
        self.assertEqual(len(self.master.mq.qrefs), 2)

        qref = self.master.mq.qrefs[1]
        self.assertEqual(qref.filter, ('changes', None, 'new'))

        # invoke the callback with the change, and check the result
        qref.callback('change.12934.new', msg)
        self.assertEqual(change_received[0], expected_result)

    async def test_change_consumption_defaults(self) -> None:
        # all changes are important by default
        await self.do_test_change_consumption({}, True)

    async def test_change_consumption_fileIsImportant_True(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: True}, True)

    async def test_change_consumption_fileIsImportant_False(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: False}, False)

    async def test_change_consumption_fileIsImportant_exception(self) -> None:
        await self.do_test_change_consumption({"fileIsImportant": lambda c: 1 / 0}, None)

        self.assertEqual(1, len(self.flushLoggedErrors(ZeroDivisionError)))

    async def test_change_consumption_change_filter_True(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: True
        await self.do_test_change_consumption({"change_filter": cf}, True)

    async def test_change_consumption_change_filter_False(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption({"change_filter": cf}, None)

    async def test_change_consumption_change_filter_gerrit_ref_updates(self) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_change_filter_gerrit_ref_updates_with_refs(
        self,
    ) -> None:
        cf = mock.Mock()
        cf.filter_change = lambda c: False
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'refs/changes/123'},
        )

    async def test_change_consumption_change_filter_gerrit_filters_branch_new(
        self,
    ) -> None:
        cf = filter.ChangeFilter(branch='master')
        await self.do_test_change_consumption(
            {'change_filter': cf},
            True,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_change_filter_gerrit_filters_branch_new_not_match(
        self,
    ) -> None:
        cf = filter.ChangeFilter(branch='other')
        await self.do_test_change_consumption(
            {'change_filter': cf},
            None,
            change_kwargs={'category': 'ref-updated', 'branch': 'master'},
        )

    async def test_change_consumption_fileIsImportant_False_onlyImportant(self) -> None:
        await self.do_test_change_consumption(
            {"fileIsImportant": lambda c: False, "onlyImportant": True}, None
        )

    async def test_change_consumption_fileIsImportant_True_onlyImportant(self) -> None:
        await self.do_test_change_consumption(
            {"fileIsImportant": lambda c: True, "onlyImportant": True}, True
        )

    async def test_activation(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])
        sched.activate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]
        sched.deactivate = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]

        # set the schedulerid, and claim the scheduler on another master
        await self.setSchedulerToMaster(self.OTHER_MASTER_ID)

        await sched.startService()
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 2)
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 5)
        self.reactor.advance(sched.POLL_INTERVAL_SEC / 5)
        self.assertFalse(sched.activate.called)
        self.assertFalse(sched.deactivate.called)
        self.assertFalse(sched.isActive())
        # objectid is attached by the test helper
        self.assertEqual(sched.serviceid, self.SCHEDULERID)

        # clear that masterid
        await sched.stopService()
        await self.setSchedulerToMaster(None)
        await sched.startService()
        self.reactor.advance(sched.POLL_INTERVAL_SEC)
        self.assertTrue(sched.activate.called)
        self.assertFalse(sched.deactivate.called)
        self.assertTrue(sched.isActive())

        # stop the service and see that deactivate is called
        await sched.stopService()
        self.assertTrue(sched.activate.called)
        self.assertTrue(sched.deactivate.called)
        self.assertFalse(sched.isActive())

    async def test_activation_claim_raises(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])

        # set the schedulerid, and claim the scheduler on another master
        await self.setSchedulerToMaster(self.OTHER_MASTER_ID)

        await sched.startService()
        self.assertFalse(sched.isActive())

    async def test_activation_activate_fails(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['a'])

        def activate() -> None:
            raise RuntimeError('oh noes')

        sched.activate = activate  # type: ignore[assignment, method-assign]

        await sched.startService()
        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))

    async def do_addBuildsetForSourceStampsWithDefaults(
        self,
        codebases: dict[str, dict[str, str]],
        sourcestamps: list[dict[str, Any]],
        exp_sourcestamps: list[dict[str, Any]],
    ) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'], codebases=codebases)
        bsid, brids = await sched.addBuildsetForSourceStampsWithDefaults(
            reason='power', sourcestamps=sourcestamps, waited_for=False
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        call = self.master.data.updates.addBuildset.mock_calls[0]  # type: ignore[attr-defined]

        def sourceStampKey(sourceStamp: dict[str, Any]) -> tuple[str, str]:
            repository = sourceStamp.get('repository', '')
            if repository is None:
                repository = ''
            branch = sourceStamp.get('branch', '') if not None else ''
            if branch is None:
                branch = ''
            return (repository, branch)

        self.assertEqual(
            sorted(call[2]['sourcestamps'], key=sourceStampKey),
            sorted(exp_sourcestamps, key=sourceStampKey),
        )

    async def test_addBuildsetForSourceStampsWithDefaults(self) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
        }
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
            {'codebase': 'cbB', 'revision': 'BB'},
        ]
        exp_sourcestamps = [
            {
                'repository': 'svn://B..',
                'branch': 'stable',
                'revision': 'BB',
                'codebase': 'cbB',
                'project': '',
            },
            {
                'repository': 'svn://A..',
                'branch': 'AA',
                'project': '',
                'revision': '13579',
                'codebase': 'cbA',
            },
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForSourceStampsWithDefaults_fill_in_codebases(self) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
        }
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
        ]
        exp_sourcestamps = [
            {
                'repository': 'svn://B..',
                'branch': 'stable',
                'revision': '24680',
                'codebase': 'cbB',
                'project': '',
            },
            {
                'repository': 'svn://A..',
                'branch': 'AA',
                'project': '',
                'revision': '13579',
                'codebase': 'cbA',
            },
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForSourceStampsWithDefaults_no_repository(self) -> None:
        exp_sourcestamps = [
            {'repository': '', 'branch': None, 'revision': None, 'codebase': '', 'project': ''},
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults({'': {}}, [], exp_sourcestamps)

    async def test_addBuildsetForSourceStamps_unknown_codbases(self) -> None:
        codebases: dict[str, dict[str, str]] = {}
        sourcestamps = [
            {'codebase': 'cbA', 'branch': 'AA'},
            {'codebase': 'cbB', 'revision': 'BB'},
        ]
        exp_sourcestamps = [
            {'branch': None, 'revision': 'BB', 'codebase': 'cbB', 'project': '', 'repository': ''},
            {'branch': 'AA', 'revision': None, 'codebase': 'cbA', 'project': '', 'repository': ''},
        ]
        await self.do_addBuildsetForSourceStampsWithDefaults(
            codebases, sourcestamps, exp_sourcestamps
        )

    async def test_addBuildsetForChanges_one_change(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234),
            fakedb.Change(changeid=13, sourcestampid=234),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=False, changeids=[13]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='power',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_properties(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['c'])
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234),
            fakedb.Change(changeid=14, sourcestampid=234),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='downstream', waited_for=False, changeids=[14]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='downstream',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_properties_with_virtual_builders(
        self,
    ) -> None:
        sched = await self.makeScheduler(
            name='n',
            builderNames=['c'],
            properties={'virtual_builder_name': Interpolate("myproject-%(src::branch)s")},
        )
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=234, branch='dev1', project="linux"),
            fakedb.Change(changeid=14, sourcestampid=234, branch="dev1"),
        ])
        bsid, brids = await sched.addBuildsetForChanges(
            reason='downstream', waited_for=False, changeids=[14]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={
                'virtual_builder_name': ("myproject-dev1", "Scheduler"),
                'scheduler': ('n', 'Scheduler'),
            },
            reason='downstream',
            scheduler='n',
            sourcestamps=[234],
            priority=0,
        )

    async def test_addBuildsetForChanges_multiple_changes_same_codebase(
        self,
    ) -> None:
        # This is a test for backwards compatibility
        # Changes from different repositories come together in one build
        sched = await self.makeScheduler(
            name='n', builderNames=['b', 'c'], codebases={'cb': {'repository': 'http://repo'}}
        )
        # No codebaseGenerator means all changes have codebase == ''
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=10),
            fakedb.SourceStamp(id=11),
            fakedb.SourceStamp(id=12),
            fakedb.Change(changeid=13, codebase='cb', sourcestampid=12),
            fakedb.Change(changeid=14, codebase='cb', sourcestampid=11),
            fakedb.Change(changeid=15, codebase='cb', sourcestampid=10),
        ])

        # note that the changeids are given out of order here; it should still
        # use the most recent
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=False, changeids=[14, 15, 13]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            reason='power',
            scheduler='n',
            sourcestamps=[10],  # sourcestampid from greatest changeid
            priority=0,
        )

    async def test_addBuildsetForChanges_codebases_set_multiple_codebases(
        self,
    ) -> None:
        codebases = {
            'cbA': {"repository": 'svn://A..', "branch": 'stable', "revision": '13579'},
            'cbB': {"repository": 'svn://B..', "branch": 'stable', "revision": '24680'},
            'cbC': {"repository": 'svn://C..', "branch": 'stable', "revision": '12345'},
            'cbD': {"repository": 'svn://D..'},
        }
        # Scheduler gets codebases that can be used to create extra sourcestamps
        # for repositories that have no changes
        sched = await self.makeScheduler(name='n', builderNames=['b', 'c'], codebases=codebases)
        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=912),
            fakedb.SourceStamp(id=913),
            fakedb.SourceStamp(id=914),
            fakedb.SourceStamp(id=915),
            fakedb.SourceStamp(id=916),
            fakedb.SourceStamp(id=917),
            fakedb.Change(changeid=12, codebase='cbA', sourcestampid=912),
            fakedb.Change(changeid=13, codebase='cbA', sourcestampid=913),
            fakedb.Change(changeid=14, codebase='cbA', sourcestampid=914),
            fakedb.Change(changeid=15, codebase='cbB', sourcestampid=915),
            fakedb.Change(changeid=16, codebase='cbB', sourcestampid=916),
            fakedb.Change(changeid=17, codebase='cbB', sourcestampid=917),
            # note: no changes for cbC or cbD
        ])

        # note that the changeids are given out of order here; it should still
        # use the most recent for each codebase
        bsid, brids = await sched.addBuildsetForChanges(
            reason='power', waited_for=True, changeids=[14, 12, 17, 16, 13, 15]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)

        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=True,
            builderids=[1, 2],
            external_idstring=None,
            reason='power',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[
                914,
                917,
                {
                    "branch": 'stable',
                    "repository": 'svn://C..',
                    "codebase": 'cbC',
                    "project": '',
                    "revision": '12345',
                },
                {
                    "branch": None,
                    "repository": 'svn://D..',
                    "codebase": 'cbD',
                    "project": '',
                    "revision": None,
                },
            ],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        sourcestamps = [91, {'sourcestamp': True}]
        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=sourcestamps
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            reason='whynot',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[91, {'sourcestamp': True}],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_explicit_builderNames(self) -> None:
        sched = await self.makeScheduler(name='n', builderNames=['b', 'x', 'y'])
        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot',
            waited_for=True,
            sourcestamps=[91, {'sourcestamp': True}],
            builderNames=['x', 'y'],
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=True,
            builderids=[2, 3],
            external_idstring=None,
            reason='whynot',
            scheduler='n',
            properties={
                'scheduler': ('n', 'Scheduler'),
            },
            sourcestamps=[91, {'sourcestamp': True}],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_properties(self) -> None:
        props = properties.Properties(xxx="yyy")
        sched = await self.makeScheduler(name='n', builderNames=['b'])
        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[91], properties=props
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1],
            external_idstring=None,
            properties={'xxx': ('yyy', 'TEST'), 'scheduler': ('n', 'Scheduler')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[91],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_combine_change_properties(self) -> None:
        sched = await self.makeScheduler()

        await self.master.db.insert_test_data([
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.ChangeProperty(
                changeid=25, property_name='color', property_value='["pink","Change"]'
            ),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={'scheduler': ('testsched', 'Scheduler'), 'color': ('pink', 'Change')},
            reason='whynot',
            scheduler='testsched',
            sourcestamps=[98],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_renderable_builderNames(self) -> None:
        @properties.renderer
        def names(props: properties.Properties) -> list[str] | None:
            if props.changes[0]['branch'] == 'stable':
                return ['c']
            elif props.changes[0]['branch'] == 'unstable':
                return ['a', 'b']
            return None

        sched = await self.makeScheduler(name='n', builderNames=names)

        await self.master.db.insert_test_data([
            fakedb.Builder(id=1, name='a'),
            fakedb.Builder(id=2, name='b'),
            fakedb.Builder(id=3, name='c'),
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.SourceStamp(id=99, branch='unstable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.Change(changeid=26, sourcestampid=99, branch='unstable'),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[3],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[98],
            priority=0,
        )

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='because', waited_for=False, sourcestamps=[99]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler')},
            reason='because',
            scheduler='n',
            sourcestamps=[99],
            priority=0,
        )

    async def test_addBuildsetForSourceStamp_list_of_renderable_builderNames(
        self,
    ) -> None:
        names = ['a', 'b', properties.Interpolate('%(prop:extra_builder)s')]
        sched = await self.makeScheduler(name='n', builderNames=names)

        await self.master.db.insert_test_data([
            fakedb.Builder(id=3, name='c'),
            fakedb.SourceStamp(id=98, branch='stable'),
            fakedb.Change(changeid=25, sourcestampid=98, branch='stable'),
            fakedb.ChangeProperty(
                changeid=25, property_name='extra_builder', property_value='["c","Change"]'
            ),
        ])

        bsid, brids = await sched.addBuildsetForSourceStamps(
            reason='whynot', waited_for=False, sourcestamps=[98]
        )
        self.assertEqual((bsid, brids), self.exp_bsid_brids)
        self.master.data.updates.addBuildset.assert_called_with(  # type: ignore[attr-defined]
            waited_for=False,
            builderids=[1, 2, 3],
            external_idstring=None,
            properties={'scheduler': ('n', 'Scheduler'), 'extra_builder': ('c', 'Change')},
            reason='whynot',
            scheduler='n',
            sourcestamps=[98],
            priority=0,
        )

    async def test_signature_addBuildsetForChanges(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForChanges,  # Real
            self.fake_addBuildsetForChanges,  # Real
        )
        def addBuildsetForChanges(
            self: Any,
            waited_for: Any = False,
            reason: Any = '',
            external_idstring: Any = None,
            changeids: Any = None,
            builderNames: Any = None,
            properties: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass

    async def test_signature_addBuildsetForSourceStamps(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForSourceStamps,  # Real
            self.fake_addBuildsetForSourceStamps,  # Fake
        )
        def addBuildsetForSourceStamps(
            self: Any,
            waited_for: Any = False,
            sourcestamps: Any = None,
            reason: Any = '',
            external_idstring: Any = None,
            properties: Any = None,
            builderNames: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass

    async def test_signature_addBuildsetForSourceStampsWithDefaults(self) -> None:
        sched = await self.makeScheduler(builderNames=['xxx'])

        @self.assertArgSpecMatches(
            sched.addBuildsetForSourceStampsWithDefaults,  # Real
            self.fake_addBuildsetForSourceStampsWithDefaults,  # Fake
        )
        def addBuildsetForSourceStampsWithDefaults(
            self: Any,
            reason: Any,
            sourcestamps: Any = None,
            waited_for: Any = False,
            properties: Any = None,
            builderNames: Any = None,
            priority: Any = None,
            **kw: Any,
        ) -> None:
            pass
