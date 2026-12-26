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
from twisted.trial import unittest

from buildbot.data import forceschedulers
from buildbot.schedulers.forcesched import ChoiceStringParameter
from buildbot.schedulers.forcesched import ForceScheduler
from buildbot.schedulers.forcesched import NestedParameter
from buildbot.test import fakedb
from buildbot.test.util import endpoint

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType

expected_default = {
    'all_fields': [
        {
            'columns': 1,
            'autopopulate': None,
            'default': '',
            'fields': [
                {
                    'default': '',
                    'autopopulate': None,
                    'fullName': 'username',
                    'hide': False,
                    'label': 'Your name:',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'username',
                    'need_email': True,
                    'regex': None,
                    'required': False,
                    'size': 30,
                    'tablabel': 'Your name:',
                    'type': 'username',
                    'tooltip': '',
                },
                {
                    'default': 'force build',
                    'autopopulate': None,
                    'fullName': 'reason',
                    'hide': False,
                    'label': 'reason',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'reason',
                    'regex': None,
                    'required': False,
                    'size': 20,
                    'tablabel': 'reason',
                    'type': 'text',
                    'tooltip': '',
                },
                {
                    'default': 0,
                    'autopopulate': None,
                    'fullName': 'priority',
                    'hide': False,
                    'label': 'priority',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'priority',
                    'regex': None,
                    'required': False,
                    'size': 10,
                    'tablabel': 'priority',
                    'type': 'int',
                    'tooltip': '',
                },
            ],
            'fullName': None,
            'hide': False,
            'label': '',
            'layout': 'vertical',
            'maxsize': None,
            'multiple': False,
            'name': '',
            'regex': None,
            'required': False,
            'tablabel': '',
            'type': 'nested',
            'tooltip': '',
        },
        {
            'columns': 2,
            'default': '',
            'fields': [
                {
                    'default': '',
                    'autopopulate': None,
                    'fullName': 'branch',
                    'hide': False,
                    'label': 'Branch:',
                    'multiple': False,
                    'maxsize': None,
                    'name': 'branch',
                    'regex': None,
                    'required': False,
                    'size': 10,
                    'tablabel': 'Branch:',
                    'type': 'text',
                    'tooltip': '',
                },
                {
                    'default': '',
                    'autopopulate': None,
                    'fullName': 'project',
                    'hide': False,
                    'label': 'Project:',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'project',
                    'regex': None,
                    'required': False,
                    'size': 10,
                    'tablabel': 'Project:',
                    'type': 'text',
                    'tooltip': '',
                },
                {
                    'default': '',
                    'autopopulate': None,
                    'fullName': 'repository',
                    'hide': False,
                    'label': 'Repository:',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'repository',
                    'regex': None,
                    'required': False,
                    'size': 10,
                    'tablabel': 'Repository:',
                    'type': 'text',
                    'tooltip': '',
                },
                {
                    'default': '',
                    'autopopulate': None,
                    'fullName': 'revision',
                    'hide': False,
                    'label': 'Revision:',
                    'maxsize': None,
                    'multiple': False,
                    'name': 'revision',
                    'regex': None,
                    'required': False,
                    'size': 10,
                    'tablabel': 'Revision:',
                    'type': 'text',
                    'tooltip': '',
                },
            ],
            'autopopulate': None,
            'fullName': None,
            'hide': False,
            'label': '',
            'layout': 'vertical',
            'maxsize': None,
            'multiple': False,
            'name': '',
            'regex': None,
            'required': False,
            'tablabel': '',
            'type': 'nested',
            'tooltip': '',
        },
    ],
    'builder_names': ['builder'],
    'button_name': 'defaultforce',
    'label': 'defaultforce',
    'name': 'defaultforce',
    'enabled': True,
}


class ForceschedulerEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = forceschedulers.ForceSchedulerEndpoint
    resourceTypeClass = forceschedulers.ForceScheduler
    maxDiff = None

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        yield self.setUpEndpoint()
        scheds = [ForceScheduler(name="defaultforce", builderNames=["builder"])]
        self.master.allSchedulers = lambda: scheds
        for sched in scheds:
            yield sched.setServiceParent(self.master)
        yield self.master.db.insert_test_data([
            fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
        ])
        yield self.master.startService()

    @defer.inlineCallbacks
    def test_get_existing(self) -> InlineCallbacksType[None]:
        res = yield self.callGet(('forceschedulers', "defaultforce"))
        self.validateData(res)
        self.assertEqual(res, expected_default)

    @defer.inlineCallbacks
    def test_get_missing(self) -> InlineCallbacksType[None]:
        res = yield self.callGet(('forceschedulers', 'foo'))
        self.assertEqual(res, None)


class ForceSchedulersEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = forceschedulers.ForceSchedulersEndpoint
    resourceTypeClass = forceschedulers.ForceScheduler
    maxDiff = None

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        yield self.setUpEndpoint()
        scheds = [ForceScheduler(name="defaultforce", builderNames=["builder"])]
        self.master.allSchedulers = lambda: scheds
        for sched in scheds:
            yield sched.setServiceParent(self.master)
        yield self.master.db.insert_test_data([
            fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
        ])
        yield self.master.startService()

    @defer.inlineCallbacks
    def test_get_existing(self) -> InlineCallbacksType[None]:
        res = yield self.callGet(('forceschedulers',))
        self.assertEqual(res, [expected_default])


class DynamicChoices(ChoiceStringParameter):
    @defer.inlineCallbacks
    def getChoices(
        self, master: Any, scheduler: Any, buildername: str | None
    ) -> InlineCallbacksType[set[str]]:
        builders = yield master.data.get(('builders',))
        return {f'{b["name"]} for {scheduler.name} of {buildername}' for b in builders}


class BrokenChoices(ChoiceStringParameter):
    result: Any = None

    def getChoices(self, master: Any, scheduler: Any, buildername: str | None) -> Any:
        return self.result()


class ForceSchedulersDynamicChoices(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = forceschedulers.ForceSchedulersEndpoint
    resourceTypeClass = forceschedulers.ForceScheduler

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        yield self.setUpEndpoint()

    @defer.inlineCallbacks
    def set_up_scheduler(
        self, *properties: Any, builderNames: list[str]
    ) -> InlineCallbacksType[None]:
        sched = ForceScheduler(name="force", builderNames=builderNames, properties=list(properties))
        self.master.allSchedulers = lambda: [sched]
        yield sched.setServiceParent(self.master)
        yield self.master.db.insert_test_data([
            fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
            fakedb.Builder(id=1, name="builder"),
        ])
        yield self.master.startService()

    @defer.inlineCallbacks
    def get_fields(self, *path: Any) -> InlineCallbacksType[list[dict[str, Any]]]:
        res = yield self.callGet((*path, 'forceschedulers'))
        for sched in res:
            self.validateData(sched)
        return res[0]['all_fields'][2:]

    @defer.inlineCallbacks
    def test_choices_of_builder(self) -> InlineCallbacksType[None]:
        yield self.set_up_scheduler(
            DynamicChoices(name='top'),
            NestedParameter(name='group', fields=[DynamicChoices(name='nested')]),
            builderNames=["builder", "other"],
        )
        for path, buildername in [(('builders', 1), 'builder'), ((), None)]:
            top, group = yield self.get_fields(*path)
            choices = [f'builder for force of {buildername}']
            self.assertEqual(top['choices'], choices)
            self.assertEqual(group['fields'][0]['choices'], choices)
            self.assertEqual(group['fields'][0]['fullName'], 'group_nested')

    @defer.inlineCallbacks
    def test_choices_of_only_builder(self) -> InlineCallbacksType[None]:
        class GeneratedChoices(ChoiceStringParameter):
            def getChoices(self, master: Any, scheduler: Any, buildername: str | None) -> Any:
                yield buildername

        yield self.set_up_scheduler(GeneratedChoices(name='p'), builderNames=["builder"])
        (field,) = yield self.get_fields()
        self.assertEqual(field['choices'], ['builder'])

    @defer.inlineCallbacks
    def test_choices_set_by_getSpec(self) -> InlineCallbacksType[None]:
        class SpecChoices(ChoiceStringParameter):
            def getSpec(self) -> dict[str, Any]:
                self.choices = ['computed']
                return super().getSpec()

        param = SpecChoices(name='p')
        yield self.set_up_scheduler(param, builderNames=["builder"])
        yield self.get_fields('builders', 1)
        self.assertEqual(param.getFromKwargs({'p': ['computed']}), 'computed')

    @defer.inlineCallbacks
    def test_broken_choices(self) -> InlineCallbacksType[None]:
        def fail_sync() -> None:
            raise RuntimeError('sync')

        yield self.set_up_scheduler(
            *[
                BrokenChoices(name=name, choices=['static'], result=result)
                for name, result in [
                    ('sync', fail_sync),
                    ('async', lambda: defer.fail(RuntimeError('async'))),
                    ('none', lambda: None),
                ]
            ],
            builderNames=["builder"],
        )
        fields = yield self.get_fields('builders', 1)
        self.assertEqual([field['choices'] for field in fields], [['static']] * 3)
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 2)
        self.assertEqual(len(self.flushLoggedErrors(TypeError)), 1)
