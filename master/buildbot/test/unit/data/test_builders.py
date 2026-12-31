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

from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot.data import builders
from buildbot.data import resultspec
from buildbot.db.builders import BuilderModel
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import endpoint
from buildbot.test.util import interfaces
from buildbot.util.twisted import async_to_deferred


class BuilderEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = builders.BuilderEndpoint
    resourceTypeClass = builders.Builder

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()
        await self.master.db.insert_test_data([
            fakedb.Builder(id=1, name='buildera'),
            fakedb.Builder(id=2, name='builderb'),
            fakedb.Builder(id=3, name='builder unicode \N{SNOWMAN}'),
            fakedb.Master(id=13),
            fakedb.BuilderMaster(id=1, builderid=2, masterid=13),
        ])

    async def test_get_existing(self) -> None:
        builder = await self.callGet(('builders', 2))

        self.validateData(builder)
        self.assertEqual(builder['name'], 'builderb')

    async def test_get_missing(self) -> None:
        builder = await self.callGet(('builders', 99))

        self.assertEqual(builder, None)

    @async_to_deferred
    async def test_get_by_name(self) -> None:
        builder = await self.callGet(('builders', 'builderb'))

        self.validateData(builder)
        self.assertEqual(builder['builderid'], 2)
        self.assertEqual(builder['name'], 'builderb')

    @async_to_deferred
    async def test_get_unicode_by_name(self) -> None:
        builder = await self.callGet(('builders', 'builder unicode \N{SNOWMAN}'))

        self.validateData(builder)
        self.assertEqual(builder['builderid'], 3)
        self.assertEqual(builder['name'], 'builder unicode \N{SNOWMAN}')

    async def test_get_missing_with_name(self) -> None:
        builder = await self.callGet(('builders', 'builderc'))

        self.assertEqual(builder, None)

    async def test_get_existing_with_master(self) -> None:
        builder = await self.callGet(('masters', 13, 'builders', 2))

        self.validateData(builder)
        self.assertEqual(builder['name'], 'builderb')

    async def test_get_existing_with_different_master(self) -> None:
        builder = await self.callGet(('masters', 14, 'builders', 2))

        self.assertEqual(builder, None)

    async def test_get_missing_with_master(self) -> None:
        builder = await self.callGet(('masters', 13, 'builders', 99))

        self.assertEqual(builder, None)


class BuildersEndpoint(endpoint.EndpointMixin, unittest.TestCase):
    endpointClass = builders.BuildersEndpoint
    resourceTypeClass = builders.Builder

    async def setUp(self) -> None:  # type: ignore[override]
        await self.setUpEndpoint()
        await self.master.db.insert_test_data([
            fakedb.Project(id=201, name='project201'),
            fakedb.Project(id=202, name='project202'),
            fakedb.Builder(id=1, name='buildera'),
            fakedb.Builder(id=2, name='builderb'),
            fakedb.Builder(id=3, name='builderTagA', projectid=201),
            fakedb.Builder(id=4, name='builderTagB', projectid=201),
            fakedb.Builder(id=5, name='builderTagAB', projectid=202),
            fakedb.Tag(id=3, name="tagA"),
            fakedb.Tag(id=4, name="tagB"),
            fakedb.BuildersTags(builderid=3, tagid=3),
            fakedb.BuildersTags(builderid=4, tagid=4),
            fakedb.BuildersTags(builderid=5, tagid=3),
            fakedb.BuildersTags(builderid=5, tagid=4),
            fakedb.Master(id=13),
            fakedb.BuilderMaster(id=1, builderid=2, masterid=13),
            fakedb.Worker(id=1, name='zero'),
            fakedb.ConnectedWorker(id=1, workerid=1, masterid=13),
            fakedb.ConfiguredWorker(id=1, workerid=1, buildermasterid=1),
        ])

    async def test_get(self) -> None:
        builders = await self.callGet(('builders',))

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [1, 2, 3, 4, 5])

    async def test_get_masterid(self) -> None:
        builders = await self.callGet(('masters', 13, 'builders'))

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [2])

    async def test_get_projectid(self) -> None:
        builders = await self.callGet(('projects', 201, 'builders'))

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [3, 4])

    @async_to_deferred
    async def test_get_workerid(self) -> None:
        builders = await self.callGet(('workers', 1, 'builders'))

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [2])

    async def test_get_builderid_filter(self) -> None:
        resultSpec = resultspec.ResultSpec(filters=[resultspec.Filter('builderid', 'eq', [3, '5'])])
        builders = await self.callGet(('builders',), resultSpec=resultSpec)

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [3, 5])
        self.assertEqual(resultSpec.filters, [])

    async def test_get_masterid_missing(self) -> None:
        builders = await self.callGet(('masters', 14, 'builders'))

        self.assertEqual(sorted([b['builderid'] for b in builders]), [])

    async def test_get_contains_one_tag(self) -> None:
        resultSpec = resultspec.ResultSpec(
            filters=[resultspec.Filter('tags', 'contains', ["tagA"])]
        )
        builders = await self.callGet(('builders',))

        builders = resultSpec.apply(builders)

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [3, 5])

    async def test_get_contains_two_tags(self) -> None:
        resultSpec = resultspec.ResultSpec(
            filters=[resultspec.Filter('tags', 'contains', ["tagA", "tagB"])]
        )
        builders = await self.callGet(('builders',))

        builders = resultSpec.apply(builders)

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [3, 4, 5])

    async def test_get_contains_two_tags_one_unknown(self) -> None:
        resultSpec = resultspec.ResultSpec(
            filters=[resultspec.Filter('tags', 'contains', ["tagA", "tagC"])]
        )
        builders = await self.callGet(('builders',))

        builders = resultSpec.apply(builders)

        for b in builders:
            self.validateData(b)

        self.assertEqual(sorted([b['builderid'] for b in builders]), [3, 5])


class Builder(interfaces.InterfaceTests, TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantMq=True, wantDb=True, wantData=True)
        self.rtype = builders.Builder(self.master)  # type: ignore[arg-type]
        await self.master.db.insert_test_data([
            fakedb.Master(id=13),
            fakedb.Master(id=14),
        ])

    def test_signature_findBuilderId(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.findBuilderId,  # fake
            self.rtype.findBuilderId,
        )  # real
        def findBuilderId(self: object, name: str) -> None:
            pass

    def test_findBuilderId(self) -> None:
        # this just passes through to the db method, so test that
        rv = defer.succeed(None)
        self.master.db.builders.findBuilderId = mock.Mock(return_value=rv)  # type: ignore[method-assign]
        self.assertIdentical(self.rtype.findBuilderId('foo'), rv)

    def test_signature_updateBuilderInfo(self) -> None:
        @self.assertArgSpecMatches(self.master.data.updates.updateBuilderInfo)
        def updateBuilderInfo(
            self: object,
            builderid: int,
            description: str | None,
            description_format: str | None,
            description_html: str | None,
            projectid: int,
            tags: list[int | str],
        ) -> None:
            pass

    def test_signature_updateBuilderList(self) -> None:
        @self.assertArgSpecMatches(
            self.master.data.updates.updateBuilderList,  # fake
            self.rtype.updateBuilderList,
        )  # real
        def updateBuilderList(self: object, masterid: int, builderNames: list[str]) -> None:
            pass

    async def test_updateBuilderList(self) -> None:
        # add one builder master
        await self.rtype.updateBuilderList(13, ['somebuilder'])
        self.assertEqual(
            sorted(await self.master.db.builders.getBuilders()),
            sorted([
                BuilderModel(
                    id=1,
                    masterids=[13],
                    name="somebuilder",
                ),
            ]),
        )
        self.master.mq.assertProductions([
            (('builders', '1', 'started'), {'builderid': 1, 'masterid': 13, 'name': 'somebuilder'})
        ])

        # add another
        await self.rtype.updateBuilderList(13, ['somebuilder', 'another'])

        def builderKey(builder: BuilderModel) -> int:
            return builder.id

        self.assertEqual(
            sorted(await self.master.db.builders.getBuilders(), key=builderKey),
            sorted(
                [
                    BuilderModel(
                        id=1,
                        masterids=[13],
                        name="somebuilder",
                    ),
                    BuilderModel(
                        id=2,
                        masterids=[13],
                        name="another",
                    ),
                ],
                key=builderKey,
            ),
        )
        self.master.mq.assertProductions([
            (('builders', '2', 'started'), {'builderid': 2, 'masterid': 13, 'name': 'another'})
        ])

        # add one for another master
        await self.rtype.updateBuilderList(14, ['another'])
        self.assertEqual(
            sorted(await self.master.db.builders.getBuilders(), key=builderKey),
            sorted(
                [
                    BuilderModel(
                        id=1,
                        masterids=[13],
                        name="somebuilder",
                    ),
                    BuilderModel(
                        id=2,
                        masterids=[13, 14],
                        name="another",
                    ),
                ],
                key=builderKey,
            ),
        )
        self.master.mq.assertProductions([
            (('builders', '2', 'started'), {'builderid': 2, 'masterid': 14, 'name': 'another'})
        ])

        # remove both for the first master
        await self.rtype.updateBuilderList(13, [])
        self.assertEqual(
            sorted(await self.master.db.builders.getBuilders(), key=builderKey),
            sorted(
                [
                    BuilderModel(
                        id=1,
                        name="somebuilder",
                    ),
                    BuilderModel(
                        id=2,
                        masterids=[14],
                        name="another",
                    ),
                ],
                key=builderKey,
            ),
        )

        self.master.mq.assertProductions([
            (('builders', '1', 'stopped'), {'builderid': 1, 'masterid': 13, 'name': 'somebuilder'}),
            (('builders', '2', 'stopped'), {'builderid': 2, 'masterid': 13, 'name': 'another'}),
        ])

    async def test__masterDeactivated(self) -> None:
        # this method just calls updateBuilderList, so test that.
        self.rtype.updateBuilderList = mock.Mock(spec=self.rtype.updateBuilderList)  # type: ignore[method-assign]
        self.rtype._masterDeactivated(10)  # type: ignore[unused-awaitable]
        self.rtype.updateBuilderList.assert_called_with(10, [])
