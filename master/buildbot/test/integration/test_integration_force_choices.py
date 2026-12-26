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

from buildbot.config import BuilderConfig
from buildbot.plugins import schedulers
from buildbot.plugins import steps
from buildbot.plugins import util
from buildbot.plugins import worker
from buildbot.process.factory import BuildFactory
from buildbot.process.results import SUCCESS
from buildbot.test.util.integration import RunMasterBase
from buildbot.www.rest import BadJsonRpc2

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


# '7' must not be taken for a builder id
BUILDERS = {'b1': ['w1', 'w2'], '7': ['w3'], 'team/b 2': ['w3']}


class ForceChoices(RunMasterBase):
    @defer.inlineCallbacks
    def setup_config(self, **properties: list[Any]) -> InlineCallbacksType[None]:
        factory = BuildFactory([steps.MasterShellCommand(command='true')])
        yield self.setup_master(
            {
                'protocols': {'null': {}},
                'workers': [
                    worker.LocalWorker(name, missing_timeout=0) for name in ('w1', 'w2', 'w3')
                ],
                'builders': [
                    BuilderConfig(
                        name=name,
                        workernames=workernames,
                        factory=factory,
                        canStartBuild=util.enforceChosenWorker,
                    )
                    for name, workernames in BUILDERS.items()
                ],
                'schedulers': [
                    schedulers.ForceScheduler(
                        name=name, builderNames=list(BUILDERS), properties=parameters
                    )
                    for name, parameters in properties.items()
                ],
            },
            startWorker=False,
        )

    @defer.inlineCallbacks
    def get_field(self, builder_name: str) -> InlineCallbacksType[dict[str, Any]]:
        builderid = yield self.master.data.updates.findBuilderId(builder_name)
        forms = yield self.master.data.get(('builders', builderid, 'forceschedulers'))
        form = next(form for form in forms if form['name'] == 'force')
        return form['all_fields'][-1]

    @defer.inlineCallbacks
    def test_worker_choice(self) -> InlineCallbacksType[None]:
        yield self.setup_config(force=[util.WorkerChoiceParameter()])

        field = yield self.get_field('b1')
        self.assertEqual(field['choices'], ['-any-', 'w1', 'w2'])
        field = yield self.get_field('7')
        self.assertEqual(field['choices'], ['-any-', 'w3'])

        for name in ('w2', 'w1'):
            build = yield self.doForceBuild(
                wantProperties=True, forceParams={'builderNames': ['b1'], 'workername': name}
            )
            self.assertEqual(build['results'], SUCCESS)
            self.assertEqual(build['properties']['workername'][0], name)

        with self.assertRaises(BadJsonRpc2) as e:
            yield self.doForceBuild(forceParams={'builderNames': ['b1'], 'workername': 'w3'})
        self.assertIn("'w3' does not belong to list", e.exception.message['workername'])

    @defer.inlineCallbacks
    def test_worker_choice_default(self) -> InlineCallbacksType[None]:
        yield self.setup_config(force=[util.WorkerChoiceParameter()])
        field = yield self.get_field('b1')
        build = yield self.doForceBuild(
            forceParams={'builderNames': ['b1'], 'workername': field['default']}
        )
        self.assertEqual(build['results'], SUCCESS)

    @defer.inlineCallbacks
    def test_inherit_build(self) -> InlineCallbacksType[None]:
        @defer.inlineCallbacks
        def compatible_builds(master: Any, buildername: str) -> InlineCallbacksType[list[str]]:
            choices = []
            for name in ('7', 'team/b 2'):
                builderid = yield master.data.updates.findBuilderId(name)
                builds = yield master.data.get(('builders', builderid, 'builds'))
                choices += [f"{name}/{build['number']} {build['state_string']}" for build in builds]
            return choices

        yield self.setup_config(
            release=[util.StringParameter(name='version')],
            force=[util.InheritBuildParameter(name='source', compatible_builds=compatible_builds)],
        )

        def release() -> defer.Deferred[Any]:
            return self.master.data.control(
                'force',
                {'builderNames': ['7'], 'version': '1.0', 'owner': 'me'},
                ('forceschedulers', 'release'),
            )

        yield self.doForceBuild(triggerCallback=release)

        field = yield self.get_field('b1')
        self.assertEqual(field['choices'], ['7/1 build successful'])
        for source, inherited in [
            ('7/1', {'source': '7/1', 'version': '1.0', 'orig_owner': 'me'}),
            ('team/b 2/1', {'source': 'team/b 2/1', 'version': '1.0', 'orig_owner': 'user'}),
            (None, {}),
        ]:
            params = {'source': f'{source} build successful'} if source else {}
            build = yield self.doForceBuild(
                wantProperties=True, forceParams={'builderNames': ['team/b 2'], **params}
            )
            self.assertEqual(build['results'], SUCCESS)
            properties = {
                name: value
                for name, (value, property_source) in build['properties'].items()
                if property_source == 'Force Build Form'
            }
            self.assertEqual(properties, {**inherited, 'owner': 'user', 'reason': 'force build'})

        with self.assertRaises(BadJsonRpc2) as e:
            yield self.doForceBuild(forceParams={'builderNames': ['b1'], 'source': 'b1/1'})
        self.assertIn("'b1/1' does not belong to list", e.exception.message['source'])
