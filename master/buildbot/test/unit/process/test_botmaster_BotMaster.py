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
from unittest import mock

from twisted.internet import defer
from twisted.trial import unittest

from buildbot import config
from buildbot.process import factory
from buildbot.process.botmaster import BotMaster
from buildbot.process.buildrequest import BuildRequest
from buildbot.process.results import CANCELLED
from buildbot.process.results import RETRY
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class TestCleanShutdown(TestReactorMixin, unittest.TestCase):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = yield fakemaster.make_master(self, wantData=True)
        self.botmaster = BotMaster()
        yield self.botmaster.setServiceParent(self.master)
        yield self.botmaster.startService()

    def assertReactorStopped(self, _: None = None) -> None:
        self.assertTrue(self.reactor.stop_called)

    def assertReactorNotStopped(self, _: None = None) -> None:
        self.assertFalse(self.reactor.stop_called)

    def makeFakeBuild(self, waitedFor: bool = False) -> None:
        self.fake_builder = builder = mock.Mock()
        self.build_deferred = defer.Deferred()  # type: ignore[var-annotated]

        request = mock.Mock(spec=BuildRequest)
        request.waited_for = waitedFor
        build = mock.Mock()
        build.stopBuild = self.stopFakeBuild
        build.waitUntilFinished.return_value = self.build_deferred
        build.requests = [request]
        builder.building = [build]

        self.botmaster.builders = mock.Mock()
        self.botmaster.builders.values.return_value = [builder]

    def stopFakeBuild(self, reason: str, results: int) -> defer.Deferred[None]:
        self.reason = reason
        self.results = results
        self.finishFakeBuild()
        return defer.succeed(None)

    def finishFakeBuild(self) -> None:
        self.fake_builder.building = []
        self.build_deferred.callback(None)

    # tests

    async def test_shutdown_idle(self) -> None:
        """Test that the master shuts down when it's idle"""
        await self.botmaster.cleanShutdown()
        self.assertReactorStopped()

    async def test_shutdown_busy(self) -> None:
        """Test that the master shuts down after builds finish"""
        self.makeFakeBuild()

        d = self.botmaster.cleanShutdown()

        # check that we haven't stopped yet, since there's a running build
        self.assertReactorNotStopped()

        # try to shut it down again, just to check that this does not fail
        await self.botmaster.cleanShutdown()

        # Now we cause the build to finish
        self.finishFakeBuild()
        await d

        # And now we should be stopped
        self.assertReactorStopped()

    async def test_shutdown_busy_quick(self) -> None:
        """Test that the master shuts down after builds finish"""
        self.makeFakeBuild()

        await self.botmaster.cleanShutdown(quickMode=True)

        # And now we should be stopped
        self.assertReactorStopped()
        self.assertEqual(self.results, RETRY)

    async def test_shutdown_busy_quick_cancelled(self) -> None:
        """Test that the master shuts down after builds finish"""
        self.makeFakeBuild(waitedFor=True)

        await self.botmaster.cleanShutdown(quickMode=True)

        # And now we should be stopped
        self.assertReactorStopped()
        self.assertEqual(self.results, CANCELLED)

    def test_shutdown_cancel_not_shutting_down(self) -> None:
        """Test that calling cancelCleanShutdown when none is in progress
        works"""
        # this just shouldn't fail..
        self.botmaster.cancelCleanShutdown()

    def test_shutdown_cancel(self) -> None:
        """Test that we can cancel a shutdown"""
        self.makeFakeBuild()

        _ = self.botmaster.cleanShutdown()

        # Next we check that we haven't stopped yet, since there's a running
        # build.
        self.assertReactorNotStopped()

        # the BuildRequestDistributor is still running
        # distributing child BuildRequests blocking
        # parent Build from finishing
        self.assertTrue(self.botmaster.brd.running)
        self.assertTrue(self.botmaster.brd.distribute_only_waited_childs)

        # Cancel the shutdown
        self.botmaster.cancelCleanShutdown()

        # Now we cause the build to finish
        self.finishFakeBuild()

        # We should still be running!
        self.assertReactorNotStopped()

        # and the BuildRequestDistributor should be, as well
        # no longer limiting builds to those with parents
        self.assertTrue(self.botmaster.brd.running)
        self.assertFalse(self.botmaster.brd.distribute_only_waited_childs)


class TestBotMaster(TestReactorMixin, unittest.TestCase):
    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = yield fakemaster.make_master(self, wantMq=True, wantData=True)
        self.master.mq = self.master.mq
        self.master.botmaster.disownServiceParent()
        self.botmaster = BotMaster()
        yield self.botmaster.setServiceParent(self.master)
        self.new_config = mock.Mock()
        yield self.botmaster.startService()
        self.addCleanup(self.botmaster.stopService)

    @defer.inlineCallbacks
    def test_reconfigServiceWithBuildbotConfig(self) -> InlineCallbacksType[None]:
        # check that reconfigServiceBuilders is called.
        self.patch(
            self.botmaster, 'reconfigProjects', mock.Mock(side_effect=lambda c: defer.succeed(None))
        )
        self.patch(
            self.botmaster,
            'reconfig_codebases',
            mock.Mock(side_effect=lambda c: defer.succeed(None)),
        )
        self.patch(
            self.botmaster,
            'reconfigServiceBuilders',
            mock.Mock(side_effect=lambda c: defer.succeed(None)),
        )
        self.patch(self.botmaster, 'maybeStartBuildsForAllBuilders', mock.Mock())

        new_config = mock.Mock()
        yield self.botmaster.reconfigServiceWithBuildbotConfig(new_config)

        self.botmaster.reconfigServiceBuilders.assert_called_with(new_config)  # type: ignore[attr-defined]
        self.botmaster.reconfigProjects.assert_called_with(new_config)  # type: ignore[attr-defined]
        self.botmaster.reconfig_codebases.assert_called_with(new_config)  # type: ignore[attr-defined]
        self.assertTrue(self.botmaster.maybeStartBuildsForAllBuilders.called)  # type: ignore[attr-defined]

    @defer.inlineCallbacks
    def test_reconfigServiceBuilders_add_remove(self) -> InlineCallbacksType[None]:
        bc = config.BuilderConfig(name='bldr', factory=factory.BuildFactory(), workername='f')
        self.new_config.builders = [bc]

        yield self.botmaster.reconfigServiceBuilders(self.new_config)

        bldr = self.botmaster.builders['bldr']
        self.assertIdentical(bldr.parent, self.botmaster)
        self.assertIdentical(bldr.master, self.master)
        self.assertEqual(self.botmaster.builderNames, ['bldr'])

        self.new_config.builders = []

        yield self.botmaster.reconfigServiceBuilders(self.new_config)

        self.assertIdentical(bldr.parent, None)
        self.assertIdentical(bldr.master, None)
        self.assertEqual(self.botmaster.builders, {})
        self.assertEqual(self.botmaster.builderNames, [])

    def test_maybeStartBuildsForBuilder(self) -> None:
        brd = self.botmaster.brd = mock.Mock()

        self.botmaster.maybeStartBuildsForBuilder('frank')

        brd.maybeStartBuildsOn.assert_called_once_with(['frank'])

    def test_maybeStartBuildsForWorker(self) -> None:
        brd = self.botmaster.brd = mock.Mock()
        b1 = mock.Mock(name='frank')
        b1.name = 'frank'
        b2 = mock.Mock(name='larry')
        b2.name = 'larry'
        self.botmaster.getBuildersForWorker = mock.Mock(return_value=[b1, b2])  # type: ignore[method-assign]

        self.botmaster.maybeStartBuildsForWorker('centos')

        self.botmaster.getBuildersForWorker.assert_called_once_with('centos')
        brd.maybeStartBuildsOn.assert_called_once_with(['frank', 'larry'])

    def test_maybeStartBuildsForAll(self) -> None:
        brd = self.botmaster.brd = mock.Mock()
        self.botmaster.builderNames = ['frank', 'larry']

        self.botmaster.maybeStartBuildsForAllBuilders()

        brd.maybeStartBuildsOn.assert_called_once_with(['frank', 'larry'])
