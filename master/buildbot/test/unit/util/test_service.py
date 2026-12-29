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

from buildbot import config
from buildbot.process.properties import Interpolate
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.util import service
from buildbot.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from twisted.python.failure import Failure

    from buildbot.util.twisted import InlineCallbacksType


class DeferredStartStop(service.AsyncService):
    def startService(self) -> defer.Deferred[None]:
        self.d: defer.Deferred[None] = defer.Deferred()
        return self.d

    def stopService(self) -> defer.Deferred[None]:
        self.d = defer.Deferred()
        return self.d


class AsyncMultiService(unittest.TestCase):
    def setUp(self) -> None:
        self.svc = service.AsyncMultiService()

    @defer.inlineCallbacks
    def test_empty(self) -> InlineCallbacksType[None]:
        yield self.svc.startService()
        yield self.svc.stopService()

    @defer.inlineCallbacks
    def test_waits_for_child_services(self) -> InlineCallbacksType[None]:
        child = DeferredStartStop()
        yield child.setServiceParent(self.svc)

        d: defer.Deferred[Any] = self.svc.startService()
        self.assertFalse(d.called)
        child.d.callback(None)
        self.assertTrue(d.called)

        d = self.svc.stopService()
        self.assertFalse(d.called)
        child.d.callback(None)
        self.assertTrue(d.called)

    @defer.inlineCallbacks
    def test_child_fails(self) -> InlineCallbacksType[None]:
        child = DeferredStartStop()
        yield child.setServiceParent(self.svc)

        d: defer.Deferred[Any] = self.svc.startService()
        self.assertFalse(d.called)
        child.d.errback(RuntimeError('oh noes'))
        self.assertTrue(d.called)

        @d.addErrback
        def check(f: Failure) -> None:
            f.check(RuntimeError)

        d = self.svc.stopService()
        self.assertFalse(d.called)
        child.d.errback(RuntimeError('oh noes'))
        self.assertTrue(d.called)

        @d.addErrback
        def check_again(f: Failure) -> None:
            f.check(RuntimeError)

    def test_child_starts_on_sSP(self) -> None:
        d: defer.Deferred[Any] = self.svc.startService()
        self.assertTrue(d.called)

        child = DeferredStartStop()
        d = child.setServiceParent(self.svc)
        self.assertFalse(d.called)
        child.d.callback(None)
        self.assertTrue(d.called)


class ClusteredBuildbotService(TestReactorMixin, unittest.TestCase):
    SVC_NAME = 'myName'
    SVC_ID = 20
    svc: Any

    class DummyService(service.ClusteredBuildbotService):
        pass

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = yield fakemaster.make_master(self, wantDb=True, wantData=True)
        self.svc = self.makeService()

    def makeService(
        self, attach_to_master: bool = True, name: str = SVC_NAME, serviceid: int = SVC_ID
    ) -> DummyService:
        svc = self.DummyService(name=name)

        if attach_to_master:
            svc.setServiceParent(self.master)  # type: ignore[unused-awaitable]

        self.setServiceClaimable(svc, defer.succeed(False))
        self.setActivateToReturn(svc, defer.succeed(None))
        self.setDeactivateToReturn(svc, defer.succeed(None))
        self.setGetServiceIdToReturn(svc, defer.succeed(serviceid))
        self.setUnclaimToReturn(svc, defer.succeed(None))

        return svc

    def makeMock(self, value: Any) -> mock.Mock:
        mockObj = mock.Mock()
        if isinstance(value, Exception):
            mockObj.side_effect = value
        else:
            mockObj.return_value = value
        return mockObj

    def setServiceClaimable(self, svc: DummyService, claimable: Any) -> None:
        svc._claimService = self.makeMock(claimable)  # type: ignore[method-assign]

    def setGetServiceIdToReturn(self, svc: DummyService, serviceid: Any) -> None:
        svc._getServiceId = self.makeMock(serviceid)  # type: ignore[method-assign]

    def setUnclaimToReturn(self, svc: DummyService, unclaim: Any) -> None:
        svc._unclaimService = self.makeMock(unclaim)  # type: ignore[method-assign]

    def setActivateToReturn(self, svc: DummyService, activate: Any) -> None:
        svc.activate = self.makeMock(activate)  # type: ignore[method-assign]

    def setDeactivateToReturn(self, svc: DummyService, deactivate: Any) -> None:
        svc.deactivate = self.makeMock(deactivate)  # type: ignore[method-assign]

    def test_name_PreservesUnicodePromotion(self) -> None:
        svc = self.makeService(name='n')

        self.assertIsInstance(svc.name, str)
        self.assertEqual(svc.name, 'n')

    def test_name_GetsUnicodePromotion(self) -> None:
        svc = self.makeService(name='n')

        self.assertIsInstance(svc.name, str)
        self.assertEqual(svc.name, 'n')

    def test_compare(self) -> None:
        a = self.makeService(attach_to_master=False, name='a', serviceid=20)
        b1 = self.makeService(attach_to_master=False, name='b', serviceid=21)
        b2 = self.makeService(attach_to_master=False, name='b', serviceid=21)  # same args as 'b1'
        b3 = self.makeService(attach_to_master=False, name='b', serviceid=20)  # same id as 'a'

        self.assertTrue(a == a)  # noqa: PLR0124
        self.assertTrue(a != b1)
        self.assertTrue(a != b2)
        self.assertTrue(a != b3)

        self.assertTrue(b1 != a)
        self.assertTrue(b1 == b1)  # noqa: PLR0124
        self.assertTrue(b1 == b2)
        self.assertTrue(b1 == b3)

    def test_create_NothingCalled(self) -> None:
        # None of the member functions get called until startService happens
        self.assertFalse(self.svc.activate.called)
        self.assertFalse(self.svc.deactivate.called)
        self.assertFalse(self.svc._getServiceId.called)
        self.assertFalse(self.svc._claimService.called)
        self.assertFalse(self.svc._unclaimService.called)

    def test_create_IsInactive(self) -> None:
        # starts in inactive state
        self.assertFalse(self.svc.isActive())

    def test_create_HasNoServiceIdYet(self) -> None:
        # has no service id at first
        self.assertIdentical(self.svc.serviceid, None)

    def test_start_UnclaimableSoNotActiveYet(self) -> None:
        self.svc.startService()

        self.assertFalse(self.svc.isActive())

    def test_start_GetsServiceIdAssigned(self) -> None:
        self.svc.startService()

        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(self.SVC_ID, self.svc.serviceid)

    def test_start_WontPollYet(self) -> None:
        self.svc.startService()

        # right before the poll interval, nothing has tried again yet
        self.reactor.advance(self.svc.POLL_INTERVAL_SEC * 0.95)

        self.assertEqual(0, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)

        self.assertFalse(self.svc.isActive())

    @defer.inlineCallbacks
    def test_start_PollButClaimFails(self) -> InlineCallbacksType[None]:
        yield self.svc.startService()

        # at the POLL time, it gets called again, but we're still inactive...
        self.reactor.advance(self.svc.POLL_INTERVAL_SEC * 1.05)

        self.assertEqual(0, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(2, self.svc._claimService.call_count)

        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)

        self.assertEqual(False, self.svc.isActive())

    def test_start_PollsPeriodically(self) -> None:
        NUMBER_OF_POLLS = 15

        self.svc.startService()

        for _ in range(NUMBER_OF_POLLS):
            self.reactor.advance(self.svc.POLL_INTERVAL_SEC)

        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1 + NUMBER_OF_POLLS, self.svc._claimService.call_count)

    def test_start_ClaimSucceeds(self) -> None:
        self.setServiceClaimable(self.svc, defer.succeed(True))

        self.svc.startService()

        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)

        self.assertEqual(True, self.svc.isActive())

    def test_start_PollingAfterClaimSucceedsDoesNothing(self) -> None:
        self.setServiceClaimable(self.svc, defer.succeed(True))

        self.svc.startService()

        # another epoch shouldn't do anything further...
        self.reactor.advance(self.svc.POLL_INTERVAL_SEC * 2)

        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)

        self.assertEqual(True, self.svc.isActive())

    def test_stopWhileStarting_NeverActive(self) -> None:
        self.svc.startService()
        #   .. claim fails

        stopDeferred = self.svc.stopService()

        # a stop at this point unwinds things immediately
        self.successResultOf(stopDeferred)

        # advance the clock, and nothing should happen
        self.reactor.advance(self.svc.POLL_INTERVAL_SEC * 2)

        self.assertEqual(1, self.svc._claimService.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)
        self.assertEqual(0, self.svc.deactivate.call_count)

        self.assertFalse(self.svc.isActive())

    def test_stop_AfterActivated(self) -> None:
        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.svc.startService()

        # now deactivate:
        stopDeferred = self.svc.stopService()

        # immediately stops
        self.successResultOf(stopDeferred)

        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(1, self.svc.deactivate.call_count)

        self.assertEqual(False, self.svc.isActive())

    def test_stop_AfterActivated_NoDeferred(self) -> None:
        # set all the child-class functions to return non-deferreds,
        # just to check we can handle both:
        self.setServiceClaimable(self.svc, True)
        self.setActivateToReturn(self.svc, None)
        self.setDeactivateToReturn(self.svc, None)
        self.setGetServiceIdToReturn(self.svc, self.SVC_ID)
        self.setUnclaimToReturn(self.svc, None)

        self.svc.startService()

        # now deactivate:
        stopDeferred = self.svc.stopService()

        # immediately stops
        self.successResultOf(stopDeferred)

        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(1, self.svc.deactivate.call_count)

        self.assertEqual(False, self.svc.isActive())

    def test_stopWhileStarting_getServiceIdTakesForever(self) -> None:
        # create a deferred that will take a while...
        svcIdDeferred = defer.Deferred()  # type: ignore[var-annotated]
        self.setGetServiceIdToReturn(self.svc, svcIdDeferred)

        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.svc.startService()

        # stop before it has the service id (the svcIdDeferred is stuck)
        stopDeferred = self.svc.stopService()

        self.assertNoResult(stopDeferred)

        # .. no deactivates yet....
        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc.activate.call_count)
        self.assertEqual(0, self.svc._claimService.call_count)
        self.assertEqual(False, self.svc.isActive())

        # then let service id part finish
        svcIdDeferred.callback(None)

        # ... which will cause the stop to also finish
        self.successResultOf(stopDeferred)

        # and everything else should unwind too:
        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)

        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)

        self.assertEqual(False, self.svc.isActive())

    def test_stopWhileStarting_claimServiceTakesForever(self) -> None:
        # create a deferred that will take a while...
        claimDeferred = defer.Deferred()  # type: ignore[var-annotated]
        self.setServiceClaimable(self.svc, claimDeferred)

        self.svc.startService()
        #   .. claim is still pending here

        # stop before it's done activating
        stopDeferred = self.svc.stopService()

        self.assertNoResult(stopDeferred)

        # .. no deactivates yet....
        self.assertEqual(0, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)
        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

        # then let claim succeed, but we should see things unwind
        claimDeferred.callback(True)

        # ... which will cause the stop to also finish
        self.successResultOf(stopDeferred)

        # and everything else should unwind too:
        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)
        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

    def test_stopWhileStarting_activateTakesForever(self) -> None:
        """If activate takes forever, things acquiesce nicely"""
        # create a deferreds that will take a while...
        activateDeferred = defer.Deferred()  # type: ignore[var-annotated]
        self.setActivateToReturn(self.svc, activateDeferred)

        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.svc.startService()

        # stop before it's done activating
        stopDeferred = self.svc.stopService()

        self.assertNoResult(stopDeferred)

        # .. no deactivates yet....
        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)
        self.assertEqual(0, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)
        self.assertEqual(True, self.svc.isActive())

        # then let activate finish
        activateDeferred.callback(None)

        # ... which will cause the stop to also finish
        self.successResultOf(stopDeferred)

        # and everything else should unwind too:
        self.assertEqual(1, self.svc.activate.call_count)
        self.assertEqual(1, self.svc._getServiceId.call_count)
        self.assertEqual(1, self.svc._claimService.call_count)
        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

    def test_stop_unclaimTakesForever(self) -> None:
        # create a deferred that will take a while...
        unclaimDeferred = defer.Deferred()  # type: ignore[var-annotated]
        self.setUnclaimToReturn(self.svc, unclaimDeferred)

        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.svc.startService()

        # stop before it's done activating
        stopDeferred = self.svc.stopService()

        self.assertNoResult(stopDeferred)

        # .. no deactivates yet....
        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

        # then let unclaim part finish
        unclaimDeferred.callback(None)
        # ... which will cause the stop to finish
        self.successResultOf(stopDeferred)

        # and everything should unwind:
        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

    def test_stop_deactivateTakesForever(self) -> None:
        # create a deferred that will take a while...
        deactivateDeferred = defer.Deferred()  # type: ignore[var-annotated]
        self.setDeactivateToReturn(self.svc, deactivateDeferred)

        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.svc.startService()

        # stop before it's done activating
        stopDeferred = self.svc.stopService()

        self.assertNoResult(stopDeferred)

        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(0, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

        # then let deactivate finish
        deactivateDeferred.callback(None)
        # ... which will cause the stop to finish
        self.successResultOf(stopDeferred)

        # and everything else should unwind too:
        self.assertEqual(1, self.svc.deactivate.call_count)
        self.assertEqual(1, self.svc._unclaimService.call_count)
        self.assertEqual(False, self.svc.isActive())

    def test_claim_raises(self) -> None:
        self.setServiceClaimable(self.svc, RuntimeError())

        self.svc.startService()

        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))
        self.assertEqual(False, self.svc.isActive())

    @defer.inlineCallbacks
    def test_activate_raises(self) -> InlineCallbacksType[None]:
        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.setActivateToReturn(self.svc, RuntimeError())

        yield self.svc.startService()

        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))
        # half-active: we actually return True in this case:
        self.assertEqual(True, self.svc.isActive())

    def test_deactivate_raises(self) -> None:
        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.setDeactivateToReturn(self.svc, RuntimeError())

        self.svc.startService()
        self.svc.stopService()

        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))
        self.assertEqual(False, self.svc.isActive())

    def test_unclaim_raises(self) -> None:
        self.setServiceClaimable(self.svc, defer.succeed(True))
        self.setUnclaimToReturn(self.svc, RuntimeError())

        self.svc.startService()
        self.svc.stopService()

        self.assertEqual(1, len(self.flushLoggedErrors(RuntimeError)))
        self.assertEqual(False, self.svc.isActive())


class MyService(service.BuildbotService):
    def checkConfig(self, foo: int, a: int | None = None) -> defer.Deferred[bool]:
        if a is None:
            config.error("a must be specified")
        return defer.succeed(True)

    def reconfigService(self, *argv: Any, **kwargs: Any) -> defer.Deferred[None]:
        self.config = argv, kwargs
        return defer.succeed(None)


class fakeConfig:
    pass


class fakeMaster(service.MasterService, service.ReconfigurableServiceMixin):
    pass


def makeFakeMaster() -> Any:
    m = fakeMaster()
    m.db = mock.Mock()  # type: ignore[attr-defined]
    return m


class BuildbotService(unittest.TestCase):
    def setUp(self) -> None:
        self.master = makeFakeMaster()

    @defer.inlineCallbacks
    def prepareService(self) -> InlineCallbacksType[MyService]:
        self.master.config = fakeConfig()
        serv = MyService(1, a=2, name="basic")
        yield serv.setServiceParent(self.master)
        yield self.master.startService()
        yield serv.reconfigServiceWithSibling(serv)
        return serv

    @defer.inlineCallbacks
    def testNominal(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        self.assertEqual(self.master.namedServices["basic"].config, ((1,), {"a": 2}))

    @defer.inlineCallbacks
    def testConfigDict(self) -> InlineCallbacksType[None]:
        serv = yield self.prepareService()
        self.assertEqual(
            serv.getConfigDict(),
            {
                'args': (1,),
                'class': 'buildbot.test.unit.util.test_service.MyService',
                'kwargs': {'a': 2},
                'name': 'basic',
            },
        )

    def testNoName(self) -> None:
        with self.assertRaises(ValueError):
            MyService(1, a=2)

    def testChecksDone(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            MyService(1, name="foo")


class BuildbotServiceManager(unittest.TestCase):
    def setUp(self) -> None:
        self.master = makeFakeMaster()

    @defer.inlineCallbacks
    def prepareService(self) -> InlineCallbacksType[MyService]:
        self.master.config = fakeConfig()
        serv = MyService(1, a=2, name="basic")
        self.master.config.services = {"basic": serv}
        self.manager = service.BuildbotServiceManager()
        yield self.manager.setServiceParent(self.master)
        yield self.master.startService()
        yield self.master.reconfigServiceWithBuildbotConfig(self.master.config)
        return serv

    @defer.inlineCallbacks
    def testNominal(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        self.assertEqual(self.manager.namedServices["basic"].config, ((1,), {"a": 2}))

    @defer.inlineCallbacks
    def testReconfigNoChange(self) -> InlineCallbacksType[None]:
        serv = yield self.prepareService()
        serv.config = None  # 'de-configure' the service
        # reconfigure with the same config
        serv2 = MyService(1, a=2, name="basic")
        self.master.config.services = {"basic": serv2}

        # reconfigure the master
        yield self.master.reconfigServiceWithBuildbotConfig(self.master.config)
        # the first service is still used
        self.assertIdentical(self.manager.namedServices["basic"], serv)
        # the second service is not used
        self.assertNotIdentical(self.manager.namedServices["basic"], serv2)

        # reconfigServiceWithConstructorArgs was not called
        self.assertEqual(serv.config, None)

    @defer.inlineCallbacks
    def testReconfigWithChanges(self) -> InlineCallbacksType[None]:
        serv = yield self.prepareService()
        serv.config = None  # 'de-configure' the service

        # reconfigure with the different config
        serv2 = MyService(1, a=4, name="basic")
        self.master.config.services = {"basic": serv2}

        # reconfigure the master
        yield self.master.reconfigServiceWithBuildbotConfig(self.master.config)
        # the first service is still used
        self.assertIdentical(self.manager.namedServices["basic"], serv)
        # the second service is not used
        self.assertNotIdentical(self.manager.namedServices["basic"], serv2)

        # reconfigServiceWithConstructorArgs was called with new config
        self.assertEqual(serv.config, ((1,), {"a": 4}))

    def testNoName(self) -> None:
        with self.assertRaises(ValueError):
            MyService(1, a=2)

    def testChecksDone(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            MyService(1, name="foo")

    @defer.inlineCallbacks
    def testReconfigWithNew(self) -> InlineCallbacksType[None]:
        serv = yield self.prepareService()

        # reconfigure with the new service
        serv2 = MyService(1, a=4, name="basic2")
        self.master.config.services['basic2'] = serv2

        # the second service is not there yet
        self.assertIdentical(self.manager.namedServices.get("basic2"), None)

        # reconfigure the master
        yield self.master.reconfigServiceWithBuildbotConfig(self.master.config)

        # the first service is still used
        self.assertIdentical(self.manager.namedServices["basic"], serv)
        # the second service is created
        self.assertIdentical(self.manager.namedServices["basic2"], serv2)

        # reconfigServiceWithConstructorArgs was called with new config
        self.assertEqual(serv2.config, ((1,), {"a": 4}))

    @defer.inlineCallbacks
    def testReconfigWithDeleted(self) -> InlineCallbacksType[None]:
        serv = yield self.prepareService()
        self.assertEqual(serv.running, True)

        # remove all
        self.master.config.services = {}

        # reconfigure the master
        yield self.master.reconfigServiceWithBuildbotConfig(self.master.config)

        # the first service is still used
        self.assertIdentical(self.manager.namedServices.get("basic"), None)
        self.assertEqual(serv.running, False)

    @defer.inlineCallbacks
    def testConfigDict(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        self.assertEqual(
            self.manager.getConfigDict(),
            {
                'childs': [
                    {
                        'args': (1,),
                        'class': 'buildbot.test.unit.util.test_service.MyService',
                        'kwargs': {'a': 2},
                        'name': 'basic',
                    }
                ],
                'name': 'services',
            },
        )

    @defer.inlineCallbacks
    def testRenderSecrets(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        service = self.manager.namedServices['basic']
        test = yield service.renderSecrets(Interpolate('test_string'))
        self.assertEqual(test, 'test_string')

    @defer.inlineCallbacks
    def testRenderSecrets2Args(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        service = self.manager.namedServices['basic']
        test, test2 = yield service.renderSecrets(
            Interpolate('test_string'), 'ok_for_non_renderable'
        )
        self.assertEqual(test, 'test_string')
        self.assertEqual(test2, 'ok_for_non_renderable')

    @defer.inlineCallbacks
    def testRenderSecretsWithTuple(self) -> InlineCallbacksType[None]:
        yield self.prepareService()
        service = self.manager.namedServices['basic']
        test = yield service.renderSecrets(('user', Interpolate('test_string')))
        self.assertEqual(test, ('user', 'test_string'))

    @async_to_deferred
    async def test_service_name_collision(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            self.master.config = fakeConfig()
            service = MyService(1, name="service")
            self.master.config.services = [service, service]
            self.manager = service.BuildbotServiceManager()  # type: ignore[attr-defined]
            await self.manager.setServiceParent(self.master)
            await self.master.startService()
            await self.master.reconfigServiceWithBuildbotConfig(self.master.config)


class UnderTestSharedService(service.SharedService):
    def __init__(self, arg1: Any = None) -> None:
        super().__init__()


class UnderTestDependentService(service.AsyncService):
    @defer.inlineCallbacks
    def startService(self) -> InlineCallbacksType[None]:
        self.dependent = yield UnderTestSharedService.getService(self.parent)

    def stopService(self) -> None:
        assert self.dependent.running


class SharedService(unittest.TestCase):
    @defer.inlineCallbacks
    def test_bad_constructor(self) -> InlineCallbacksType[None]:
        parent = service.AsyncMultiService()
        with self.assertRaises(TypeError):
            yield UnderTestSharedService.getService(parent, arg2="foo")

    @defer.inlineCallbacks
    def test_creation(self) -> InlineCallbacksType[None]:
        parent = service.AsyncMultiService()
        r = yield UnderTestSharedService.getService(parent)
        r2 = yield UnderTestSharedService.getService(parent)
        r3 = yield UnderTestSharedService.getService(parent, "arg1")
        r4 = yield UnderTestSharedService.getService(parent, "arg1")
        self.assertIdentical(r, r2)
        self.assertNotIdentical(r, r3)
        self.assertIdentical(r3, r4)
        self.assertEqual(len(list(iter(parent))), 2)

    @defer.inlineCallbacks
    def test_startup(self) -> InlineCallbacksType[None]:
        """the service starts when parent starts and stop"""
        parent = service.AsyncMultiService()
        r = yield UnderTestSharedService.getService(parent)
        self.assertEqual(r.running, 0)
        yield parent.startService()
        self.assertEqual(r.running, 1)
        yield parent.stopService()
        self.assertEqual(r.running, 0)

    @defer.inlineCallbacks
    def test_already_started(self) -> InlineCallbacksType[None]:
        """the service starts during the getService if parent already started"""
        parent = service.AsyncMultiService()
        yield parent.startService()
        r = yield UnderTestSharedService.getService(parent)
        self.assertEqual(r.running, 1)
        # then we stop the parent, and the shared service stops
        yield parent.stopService()
        self.assertEqual(r.running, 0)

    @defer.inlineCallbacks
    def test_already_stopped_last(self) -> InlineCallbacksType[None]:
        parent = service.AsyncMultiService()
        o = UnderTestDependentService()
        yield o.setServiceParent(parent)
        yield parent.startService()
        yield parent.stopService()
