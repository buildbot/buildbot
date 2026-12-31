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

from pathlib import PurePath
from typing import TYPE_CHECKING
from typing import Any
from unittest import mock

from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

from buildbot import config
from buildbot import locks
from buildbot.machine.base import Machine
from buildbot.plugins import util
from buildbot.process import properties
from buildbot.secrets.manager import SecretManager
from buildbot.test import fakedb
from buildbot.test.fake import bworkermanager
from buildbot.test.fake import fakemaster
from buildbot.test.fake import fakeprotocol
from buildbot.test.fake import worker
from buildbot.test.fake.secrets import FakeSecretStorage
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import interfaces
from buildbot.test.util import logging
from buildbot.worker import AbstractLatentWorker
from buildbot.worker import base

if TYPE_CHECKING:
    from collections.abc import Callable


class ConcreteWorker(base.AbstractWorker):
    pass


class FakeBuilder:
    def getBuilderId(self) -> defer.Deferred[int]:
        return defer.succeed(1)


class WorkerInterfaceTests(interfaces.InterfaceTests):
    wrk: Any
    callAttached: Callable[..., Any]

    def test_attr_workername(self) -> None:
        self.assertTrue(hasattr(self.wrk, 'workername'))

    def test_attr_properties(self) -> None:
        self.assertTrue(hasattr(self.wrk, 'properties'))

    def test_attr_defaultProperties(self) -> None:
        self.assertTrue(hasattr(self.wrk, 'defaultProperties'))

    async def test_attr_worker_basedir(self) -> None:
        await self.callAttached()
        self.assertIsInstance(self.wrk.worker_basedir, str)

    async def test_attr_path_module(self) -> None:
        await self.callAttached()
        self.assertTrue(hasattr(self.wrk, 'path_module'))

    async def test_attr_path_cls(self) -> None:
        await self.callAttached()
        path_cls = self.wrk.path_cls
        self.assertTrue(issubclass(path_cls, PurePath))

    async def test_attr_worker_system(self) -> None:
        await self.callAttached()
        self.assertTrue(hasattr(self.wrk, 'worker_system'))

    def test_signature_acquireLocks(self) -> None:
        @self.assertArgSpecMatches(self.wrk.acquireLocks)
        def acquireLocks(self) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_releaseLocks(self) -> None:
        @self.assertArgSpecMatches(self.wrk.releaseLocks)
        def releaseLocks(self) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_attached(self) -> None:
        @self.assertArgSpecMatches(self.wrk.attached)
        def attached(self, conn: Any) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_detached(self) -> None:
        @self.assertArgSpecMatches(self.wrk.detached)
        def detached(self) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_addWorkerForBuilder(self) -> None:
        @self.assertArgSpecMatches(self.wrk.addWorkerForBuilder)
        def addWorkerForBuilder(self, wfb: Any) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_removeWorkerForBuilder(self) -> None:
        @self.assertArgSpecMatches(self.wrk.removeWorkerForBuilder)
        def removeWorkerForBuilder(self, wfb: Any) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_buildFinished(self) -> None:
        @self.assertArgSpecMatches(self.wrk.buildFinished)
        def buildFinished(self, wfb: Any) -> None:  # type: ignore[no-untyped-def]
            pass

    def test_signature_canStartBuild(self) -> None:
        @self.assertArgSpecMatches(self.wrk.canStartBuild)
        def canStartBuild(self) -> None:  # type: ignore[no-untyped-def]
            pass


class RealWorkerItfc(TestReactorMixin, WorkerInterfaceTests, unittest.TestCase):
    def setUp(self) -> None:
        self.setup_test_reactor()
        self.wrk = ConcreteWorker('wrk', 'pa')

    async def callAttached(self) -> None:
        self.master = await fakemaster.make_master(self, wantData=True)
        await self.master.workers.disownServiceParent()
        self.workers = bworkermanager.FakeWorkerManager()
        await self.workers.setServiceParent(self.master)
        self.master.workers = self.workers
        await self.wrk.setServiceParent(self.master.workers)
        await self.master.startService()
        self.conn = fakeprotocol.FakeConnection(self.wrk)
        await self.wrk.attached(self.conn)


class FakeWorkerItfc(TestReactorMixin, WorkerInterfaceTests, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self)
        self.wrk = worker.FakeWorker(self.master)

    def callAttached(self) -> defer.Deferred[None]:
        self.conn = fakeprotocol.FakeConnection(self.wrk)
        return self.wrk.attached(self.conn)


class TestAbstractWorker(logging.LoggingMixin, TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.setUpLogging()
        self.master = await fakemaster.make_master(self, wantDb=True, wantData=True)
        self.botmaster = self.master.botmaster
        await self.master.workers.disownServiceParent()
        self.workers = self.master.workers = bworkermanager.FakeWorkerManager()
        await self.workers.setServiceParent(self.master)

    async def createWorker(
        self,
        name: str = 'bot',
        password: str = 'pass',
        attached: bool = False,
        configured: bool = True,
        **kwargs: Any,
    ) -> ConcreteWorker:
        worker = ConcreteWorker(name, password, **kwargs)
        if configured:
            await worker.setServiceParent(self.workers)
        if attached:
            worker.conn = fakeprotocol.FakeConnection(worker)
        return worker

    async def createMachine(self, name: str, configured: bool = True, **kwargs: Any) -> Machine:
        machine = Machine(name)
        if configured:
            await machine.setServiceParent(self.master.machine_manager)
        return machine

    async def test_constructor_minimal(self) -> None:
        bs = await self.createWorker('bot', 'pass')
        await bs.startService()
        self.assertEqual(bs.workername, 'bot')
        self.assertEqual(bs.password, 'pass')
        self.assertEqual(bs.max_builds, None)
        self.assertEqual(bs.notify_on_missing, [])
        self.assertEqual(bs.missing_timeout, ConcreteWorker.DEFAULT_MISSING_TIMEOUT)
        self.assertEqual(bs.properties.getProperty('workername'), 'bot')
        self.assertEqual(bs.access, [])

    async def test_constructor_secrets(self) -> None:
        fake_storage_service = FakeSecretStorage()

        secret_service = SecretManager()
        secret_service.services = [fake_storage_service]
        await secret_service.setServiceParent(self.master)

        fake_storage_service.reconfigService(secretdict={"passkey": "1234"})

        bs = await self.createWorker('bot', util.Secret('passkey'))
        await bs.startService()
        self.assertEqual(bs.password, '1234')

    async def test_constructor_full(self) -> None:
        lock1 = locks.MasterLock('lock1')
        lock2 = locks.MasterLock('lock2')
        access1 = lock1.access('counting')
        access2 = lock2.access('counting')

        bs = await self.createWorker(
            'bot',
            'pass',
            max_builds=2,
            notify_on_missing=['me@me.com'],
            missing_timeout=120,
            properties={'a': 'b'},
            locks=[access1, access2],
        )
        await bs.startService()

        self.assertEqual(bs.max_builds, 2)
        self.assertEqual(bs.notify_on_missing, ['me@me.com'])
        self.assertEqual(bs.missing_timeout, 120)
        self.assertEqual(bs.properties.getProperty('a'), 'b')
        self.assertEqual(bs.access, [access1, access2])

    async def test_constructor_notify_on_missing_not_list(self) -> None:
        bs = await self.createWorker('bot', 'pass', notify_on_missing='foo@foo.com')
        await bs.startService()
        # turned into a list:
        self.assertEqual(bs.notify_on_missing, ['foo@foo.com'])

    def test_constructor_notify_on_missing_not_string(self) -> None:
        with self.assertRaises(config.ConfigErrors):
            ConcreteWorker('bot', 'pass', notify_on_missing=['a@b.com', 13])

    async def do_test_reconfigService(
        self, old: ConcreteWorker, new: ConcreteWorker, existingRegistration: bool = True
    ) -> None:
        old.parent = self.master  # type: ignore[assignment]
        if existingRegistration:
            old.registration = bworkermanager.FakeWorkerRegistration(old)  # type: ignore[assignment]
        old.missing_timer = mock.Mock(name='missing_timer')

        if not old.running:
            await old.startService()

        await old.reconfigServiceWithSibling(new)

    async def test_reconfigService_attrs(self) -> None:
        old = await self.createWorker(
            'bot',
            'pass',
            max_builds=2,
            notify_on_missing=['me@me.com'],
            missing_timeout=120,
            properties={'a': 'b'},
        )
        new = await self.createWorker(
            'bot',
            'pass',
            configured=False,
            max_builds=3,
            notify_on_missing=['her@me.com'],
            missing_timeout=121,
            properties={'a': 'c'},
        )

        old.updateWorker = mock.Mock(side_effect=lambda: defer.succeed(None))  # type: ignore[method-assign]

        await self.do_test_reconfigService(old, new)

        self.assertEqual(old.max_builds, 3)
        self.assertEqual(old.notify_on_missing, ['her@me.com'])
        self.assertEqual(old.missing_timeout, 121)
        self.assertEqual(old.properties.getProperty('a'), 'c')
        assert old.registration is not None
        self.assertEqual(old.registration.updates, ['bot'])  # type: ignore[attr-defined]
        self.assertTrue(old.updateWorker.called)

    async def test_reconfigService_has_properties(self) -> None:
        old = await self.createWorker(name="bot", password="pass")

        await self.do_test_reconfigService(old, old)
        self.assertTrue(old.properties.getProperty('workername'), 'bot')

    async def test_setupProperties(self) -> None:
        props = properties.Properties()
        props.setProperty('foo', 1, 'Scheduler')
        props.setProperty('bar', 'bleh', 'Change')
        props.setProperty('omg', 'wtf', 'Builder')

        wrkr = await self.createWorker(
            'bot', 'passwd', defaultProperties={'bar': 'onoes', 'cuckoo': 42}
        )

        wrkr.setupProperties(props)

        self.assertEqual(props.getProperty('bar'), 'bleh')
        self.assertEqual(props.getProperty('cuckoo'), 42)

    async def test_reconfigService_initial_registration(self) -> None:
        old = await self.createWorker('bot', 'pass')
        await self.do_test_reconfigService(old, old, existingRegistration=False)
        self.assertIn('bot', self.master.workers.registrations)
        assert old.registration is not None
        self.assertEqual(old.registration.updates, ['bot'])  # type: ignore[attr-defined]

    async def test_reconfigService_builder(self) -> None:
        old = await self.createWorker('bot', 'pass')
        await self.do_test_reconfigService(old, old)

        # initial configuration, there is no builder configured
        self.assertEqual(old._configured_builderid_list, [])
        workers = await self.master.data.get(('workers',))
        self.assertEqual(len(workers[0]['configured_on']), 0)

        new = await self.createWorker('bot', 'pass', configured=False)

        # we create a fake builder, and associate to the master
        self.botmaster.builders['bot'] = [FakeBuilder()]
        await self.master.db.insert_test_data([
            fakedb.Master(id=fakedb.FakeDBConnector.MASTER_ID),
            fakedb.Builder(id=1, name='builder'),
            fakedb.BuilderMaster(builderid=1, masterid=fakedb.FakeDBConnector.MASTER_ID),
        ])
        # on reconfig, the db should see the builder configured for this worker
        await old.reconfigServiceWithSibling(new)
        self.assertEqual(old._configured_builderid_list, [1])
        workers = await self.master.data.get(('workers',))
        self.assertEqual(len(workers[0]['configured_on']), 1)
        self.assertEqual(workers[0]['configured_on'][0]['builderid'], 1)

    async def test_reconfig_service_no_machine(self) -> None:
        old = await self.createWorker('bot', 'pass')
        self.assertIsNone(old.machine)

        await self.do_test_reconfigService(old, old)
        self.assertIsNone(old.machine)

    async def test_reconfig_service_with_machine_initial(self) -> None:
        machine = await self.createMachine('machine1')
        old = await self.createWorker('bot', 'pass', machine_name='machine1')
        self.assertIsNone(old.machine)

        await self.do_test_reconfigService(old, old)
        self.assertIs(old.machine, machine)

    async def test_reconfig_service_with_unknown_machine(self) -> None:
        old = await self.createWorker('bot', 'pass', machine_name='machine1')
        self.assertIsNone(old.machine)

        await self.do_test_reconfigService(old, old)
        self.assertLogged('Unknown machine')

    @parameterized.expand([
        ('None_to_machine_initial', False, None, None, 'machine1', 'machine1'),
        ('None_to_machine', True, None, None, 'machine1', 'machine1'),
        ('machine_to_None_initial', False, 'machine1', None, None, None),
        ('machine_to_None', True, 'machine1', 'machine1', None, None),
        ('machine_to_same_machine_initial', False, 'machine1', None, 'machine1', 'machine1'),
        ('machine_to_same_machine', True, 'machine1', 'machine1', 'machine1', 'machine1'),
        ('machine_to_another_machine_initial', False, 'machine1', None, 'machine2', 'machine2'),
        ('machine_to_another_machine', True, 'machine1', 'machine1', 'machine2', 'machine2'),
    ])
    async def test_reconfig_service_machine(
        self,
        test_name: str,
        do_initial_self_reconfig: bool,
        old_machine_name: str | None,
        expected_old_machine_name: str | None,
        new_machine_name: str | None,
        expected_new_machine_name: str | None,
    ) -> None:
        machine1 = await self.createMachine('machine1')
        machine2 = await self.createMachine('machine2')

        name_to_machine = {
            None: None,
            machine1.name: machine1,
            machine2.name: machine2,
        }

        expected_old_machine = name_to_machine[expected_old_machine_name]
        expected_new_machine = name_to_machine[expected_new_machine_name]

        old = await self.createWorker('bot', 'pass', machine_name=old_machine_name)
        new = await self.createWorker(
            'bot', 'pass', configured=False, machine_name=new_machine_name
        )

        if do_initial_self_reconfig:
            await self.do_test_reconfigService(old, old)

        self.assertIs(old.machine, expected_old_machine)

        await self.do_test_reconfigService(old, new)
        self.assertIs(old.machine, expected_new_machine)

    async def test_stopService(self) -> None:
        worker = await self.createWorker()
        await worker.startService()

        reg = worker.registration

        await worker.stopService()

        assert reg is not None
        self.assertTrue(reg.unregistered)  # type: ignore[attr-defined]
        self.assertEqual(worker.registration, None)

    # FIXME: Test that reconfig properly deals with
    #   1) locks
    #   2) telling worker about builder
    #   3) missing timer
    # in both the initial config and a reconfiguration.

    def test_startMissingTimer_no_parent(self) -> None:
        bs = ConcreteWorker('bot', 'pass', notify_on_missing=['abc'], missing_timeout=10)
        bs.startMissingTimer()
        self.assertEqual(bs.missing_timer, None)

    def test_startMissingTimer_no_timeout(self) -> None:
        bs = ConcreteWorker('bot', 'pass', notify_on_missing=['abc'], missing_timeout=0)
        bs.parent = mock.Mock()  # type: ignore[assignment]
        bs.startMissingTimer()
        self.assertEqual(bs.missing_timer, None)

    def test_startMissingTimer_no_notify(self) -> None:
        bs = ConcreteWorker('bot', 'pass', missing_timeout=3600)
        bs.parent = mock.Mock()  # type: ignore[assignment]
        bs.running = True
        bs.startMissingTimer()
        self.assertNotEqual(bs.missing_timer, None)

    def test_missing_timer(self) -> None:
        bs = ConcreteWorker('bot', 'pass', notify_on_missing=['abc'], missing_timeout=100)
        bs.parent = mock.Mock()  # type: ignore[assignment]
        bs.running = True
        bs.startMissingTimer()
        self.assertNotEqual(bs.missing_timer, None)
        bs.stopMissingTimer()
        self.assertEqual(bs.missing_timer, None)

    async def test_setServiceParent_started(self) -> None:
        master = self.master
        bsmanager = master.workers
        await master.startService()
        bs = ConcreteWorker('bot', 'pass')
        await bs.setServiceParent(bsmanager)
        self.assertEqual(bs.manager, bsmanager)
        self.assertEqual(bs.parent, bsmanager)
        self.assertEqual(bsmanager.master, master)
        self.assertEqual(bs.master, master)

    async def test_setServiceParent_masterLocks(self) -> None:
        """
        http://trac.buildbot.net/ticket/2278
        """
        master = self.master
        bsmanager = master.workers
        await master.startService()
        lock = locks.MasterLock('masterlock')
        bs = ConcreteWorker('bot', 'pass', locks=[lock.access("counting")])
        await bs.setServiceParent(bsmanager)

    async def test_setServiceParent_workerLocks(self) -> None:
        """
        http://trac.buildbot.net/ticket/2278
        """
        master = self.master
        bsmanager = master.workers
        await master.startService()
        lock = locks.WorkerLock('lock')
        bs = ConcreteWorker('bot', 'pass', locks=[lock.access("counting")])
        await bs.setServiceParent(bsmanager)

    async def test_startService_paused_true(self) -> None:
        """Test that paused state is restored on a buildbot restart"""
        await self.master.db.insert_test_data([fakedb.Worker(id=9292, name='bot', paused=1)])

        worker = await self.createWorker()

        await worker.startService()

        self.assertTrue(worker.isPaused())
        self.assertFalse(worker._graceful)

    async def test_startService_graceful_true(self) -> None:
        """Test that graceful state is NOT restored on a buildbot restart"""
        await self.master.db.insert_test_data([fakedb.Worker(id=9292, name='bot', graceful=1)])

        worker = await self.createWorker()

        await worker.startService()

        self.assertFalse(worker.isPaused())
        self.assertFalse(worker._graceful)

    async def test_startService_getWorkerInfo_empty(self) -> None:
        worker = await self.createWorker()
        await worker.startService()

        self.assertEqual(len(worker.info.asDict()), 0)

        # check that a new worker row was added for this worker
        bs = await self.master.db.workers.getWorker(name='bot')
        assert bs is not None
        self.assertEqual(bs.name, 'bot')

    async def test_startService_getWorkerInfo_fromDb(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.Worker(
                id=9292,
                name='bot',
                info={
                    'admin': 'TheAdmin',
                    'host': 'TheHost',
                    'access_uri': 'TheURI',
                    'version': 'TheVersion',
                },
            )
        ])
        worker = await self.createWorker()

        await worker.startService()

        self.assertEqual(worker.workerid, 9292)

        self.assertEqual(
            worker.info.asDict(),
            {
                'version': ('TheVersion', 'Worker'),
                'admin': ('TheAdmin', 'Worker'),
                'host': ('TheHost', 'Worker'),
                'access_uri': ('TheURI', 'Worker'),
            },
        )

    async def test_attached_remoteGetWorkerInfo(self) -> None:
        worker = await self.createWorker()
        await worker.startService()

        ENVIRON: dict[str, str] = {}
        COMMANDS: dict[str, str] = {'cmd1': '1', 'cmd2': '1'}

        conn = fakeprotocol.FakeConnection(worker)
        info: dict[str, Any] = {
            'admin': 'TheAdmin',
            'host': 'TheHost',
            'access_uri': 'TheURI',
            'environ': ENVIRON,
            'basedir': 'TheBaseDir',
            'system': 'TheWorkerSystem',
            'version': 'TheVersion',
            'worker_commands': COMMANDS,
        }
        conn.info = info
        await worker.attached(conn)

        self.assertEqual(
            worker.info.asDict(),
            {
                'version': ('TheVersion', 'Worker'),
                'admin': ('TheAdmin', 'Worker'),
                'host': ('TheHost', 'Worker'),
                'access_uri': ('TheURI', 'Worker'),
                'basedir': ('TheBaseDir', 'Worker'),
                'system': ('TheWorkerSystem', 'Worker'),
            },
        )

        self.assertEqual(worker.worker_environ, ENVIRON)
        self.assertEqual(worker.worker_basedir, 'TheBaseDir')
        self.assertEqual(worker.worker_system, 'TheWorkerSystem')
        self.assertEqual(worker.worker_commands, COMMANDS)

    async def test_attached_callsMaybeStartBuildsForWorker(self) -> None:
        worker = await self.createWorker()
        await worker.startService()
        await worker.reconfigServiceWithSibling(worker)

        conn = fakeprotocol.FakeConnection(worker)
        conn.info = {}
        await worker.attached(conn)

        self.assertEqual(self.botmaster.buildsStartedForWorkers, ["bot"])

    async def test_attached_workerInfoUpdates(self) -> None:
        # put in stale info:
        await self.master.db.insert_test_data([
            fakedb.Worker(
                name='bot',
                info={
                    'admin': 'WrongAdmin',
                    'host': 'WrongHost',
                    'access_uri': 'WrongURI',
                    'version': 'WrongVersion',
                },
            )
        ])
        worker = await self.createWorker()
        await worker.startService()

        conn = fakeprotocol.FakeConnection(worker)
        conn.info = {
            'admin': 'TheAdmin',
            'host': 'TheHost',
            'access_uri': 'TheURI',
            'version': 'TheVersion',
        }
        await worker.attached(conn)

        self.assertEqual(
            worker.info.asDict(),
            {
                'version': ('TheVersion', 'Worker'),
                'admin': ('TheAdmin', 'Worker'),
                'host': ('TheHost', 'Worker'),
                'access_uri': ('TheURI', 'Worker'),
            },
        )

        # and the db is updated too:
        db_worker = await self.master.db.workers.getWorker(name="bot")

        assert db_worker is not None
        self.assertEqual(db_worker.workerinfo['admin'], 'TheAdmin')
        self.assertEqual(db_worker.workerinfo['host'], 'TheHost')
        self.assertEqual(db_worker.workerinfo['access_uri'], 'TheURI')
        self.assertEqual(db_worker.workerinfo['version'], 'TheVersion')

    async def test_double_attached(self) -> None:
        worker = await self.createWorker()
        await worker.startService()

        conn = fakeprotocol.FakeConnection(worker)
        await worker.attached(conn)
        conn = fakeprotocol.FakeConnection(worker)
        with self.assertRaisesRegex(
            AssertionError, "bot: fake_peer connecting, but we are already connected to: fake_peer"
        ):
            await worker.attached(conn)

    async def test_attached_failed_detached_on_disconnect(self) -> None:
        worker = await self.createWorker()
        await worker.startService()

        conn = fakeprotocol.FakeConnection(worker)
        info: dict[str, Any] = {'unserializable': {1}}
        conn.info = info
        with self.assertRaises(TypeError):
            await worker.attached(conn)

        conn.loseConnection()
        self.assertIsNone(worker.conn)

    async def test_detached_workerLost_before_workerDisconnected(self) -> None:
        worker = base.Worker('bot', 'pass')
        await worker.setServiceParent(self.workers)
        await worker.startService()
        conn = fakeprotocol.FakeConnection(worker)
        await worker.attached(conn)

        workerDisconnected: defer.Deferred[None] = defer.Deferred()
        self.patch(
            self.master.data.updates, 'workerDisconnected', lambda **kwargs: workerDisconnected
        )
        self.patch(self.botmaster, 'workerLost', mock.Mock())
        conn.loseConnection()
        self.botmaster.workerLost.assert_called_once_with(worker)  # type: ignore[attr-defined]
        workerDisconnected.callback(None)

    async def test_slow_workerDisconnected_keeps_new_connection_connected(
        self,
    ) -> None:
        await self.master.db.insert_test_data([fakedb.Master(id=self.master.masterid)])
        worker = await self.createWorker()
        await worker.startService()
        conn = fakeprotocol.FakeConnection(worker)
        await worker.attached(conn)

        # workerDisconnected finishes after the worker connects again
        workerDisconnected = self.master.data.updates.workerDisconnected
        release: defer.Deferred[None] = defer.Deferred()
        self.patch(
            self.master.data.updates,
            'workerDisconnected',
            lambda **kwargs: release.addCallback(lambda _: workerDisconnected(**kwargs)),
        )
        conn.loseConnection()
        d = worker.attached(fakeprotocol.FakeConnection(worker))
        release.callback(None)
        await d

        db_worker = await self.master.db.workers.getWorker(name='bot')
        assert db_worker is not None
        self.assertEqual(db_worker.connected_to, [self.master.masterid])

    async def test_worker_shutdown(self) -> None:
        worker = await self.createWorker(attached=True)
        await worker.startService()

        await worker.shutdown()
        assert worker.conn is not None
        self.assertEqual(
            worker.conn.remoteCalls,  # type: ignore[attr-defined]
            [('remoteSetBuilderList', []), ('remoteShutdown',)],
        )

    async def test_worker_shutdown_not_connected(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()

        # No exceptions should be raised here
        await worker.shutdown()

    async def test_shutdownRequested(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()

        worker.shutdownRequested()
        self.assertEqual(worker._graceful, True)

    async def test_missing_timer_missing(self) -> None:
        worker = await self.createWorker(attached=False, missing_timeout=1)
        await worker.startService()
        self.assertNotEqual(worker.missing_timer, None)
        self.reactor.advance(1)
        self.assertEqual(worker.missing_timer, None)
        self.assertEqual(
            [key for key, _ in self.master.mq.productions], [('workers', '1', 'missing')]
        )

    async def test_missing_timer_stopped(self) -> None:
        worker = await self.createWorker(attached=False, missing_timeout=1)
        await worker.startService()
        self.assertNotEqual(worker.missing_timer, None)
        await worker.stopService()
        self.assertEqual(worker.missing_timer, None)
        self.assertEqual([key for key, _ in self.master.mq.productions], [])

    async def test_worker_actions_stop(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        worker.controlWorker(("worker", 1, "stop"), {'reason': "none"})
        self.assertEqual(worker._graceful, True)

    async def test_worker_actions_kill(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        worker.controlWorker(("worker", 1, "kill"), {'reason': "none"})
        self.assertEqual(worker.conn, None)

    async def test_worker_actions_pause(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())

        worker.controlWorker(("worker", 1, "pause"), {"reason": "none"})
        self.assertEqual(worker._paused, True)
        self.assertFalse(worker.canStartBuild())

        worker.controlWorker(("worker", 1, "unpause"), {"reason": "none"})
        self.assertEqual(worker._paused, False)
        self.assertTrue(worker.canStartBuild())

    async def test_worker_quarantine_doesnt_affect_pause(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)
        self.assertFalse(worker._paused)

        # put worker into quarantine.
        # Check canStartBuild() is False, and paused state is not changed
        worker.putInQuarantine()
        self.assertFalse(worker._paused)
        self.assertFalse(worker.canStartBuild())
        self.assertIsNotNone(worker.quarantine_timer)

        # human manually pauses the worker
        worker.controlWorker(("worker", 1, "pause"), {"reason": "none"})
        self.assertTrue(worker._paused)
        self.assertFalse(worker.canStartBuild())

        # simulate wait for quarantine to end
        # Check canStartBuild() is still False, and paused state is not changed
        self.master.reactor.advance(10)
        self.assertTrue(worker._paused)
        self.assertFalse(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

    async def test_worker_quarantine_unpausing_exits_quarantine(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # put worker into quarantine whilst unpaused.
        worker.putInQuarantine()
        self.assertFalse(worker._paused)
        self.assertFalse(worker.canStartBuild())

        # pause and unpause the worker
        worker.controlWorker(("worker", 1, "pause"), {"reason": "none"})
        self.assertFalse(worker.canStartBuild())
        worker.controlWorker(("worker", 1, "unpause"), {"reason": "none"})
        self.assertTrue(worker.canStartBuild())

        # put worker into quarantine whilst paused.
        worker.controlWorker(("worker", 1, "pause"), {"reason": "none"})
        worker.putInQuarantine()
        self.assertTrue(worker._paused)
        self.assertFalse(worker.canStartBuild())

        # unpause worker should start the build
        worker.controlWorker(("worker", 1, "unpause"), {"reason": "none"})
        self.assertFalse(worker._paused)
        self.assertTrue(worker.canStartBuild())

    async def test_worker_quarantine_unpausing_doesnt_reset_timeout(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # pump up the quarantine wait time
        for quarantine_wait in (10, 20, 40, 80):
            worker.putInQuarantine()
            self.assertFalse(worker.canStartBuild())
            self.assertIsNotNone(worker.quarantine_timer)
            self.master.reactor.advance(quarantine_wait)
            self.assertTrue(worker.canStartBuild())
            self.assertIsNone(worker.quarantine_timer)

        # put worker into quarantine (160s)
        worker.putInQuarantine()
        self.assertFalse(worker._paused)
        self.assertFalse(worker.canStartBuild())

        # pause and unpause the worker to exit quarantine
        worker.controlWorker(("worker", 1, "pause"), {"reason": "none"})
        self.assertFalse(worker.canStartBuild())
        worker.controlWorker(("worker", 1, "unpause"), {"reason": "none"})
        self.assertFalse(worker._paused)
        self.assertTrue(worker.canStartBuild())

        # next build fails. check timeout is 320s
        worker.putInQuarantine()
        self.master.reactor.advance(319)
        self.assertFalse(worker.canStartBuild())
        self.assertIsNotNone(worker.quarantine_timer)
        self.master.reactor.advance(1)
        self.assertIsNone(worker.quarantine_timer)
        self.assertTrue(worker.canStartBuild())

    async def test_worker_quarantine_wait_times(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        for quarantine_wait in (10, 20, 40, 80, 160, 320, 640, 1280, 2560, 3600, 3600):
            # put worker into quarantine
            worker.putInQuarantine()
            self.assertFalse(worker.canStartBuild())
            self.assertIsNotNone(worker.quarantine_timer)

            # simulate wait just before quarantine ends
            self.master.reactor.advance(quarantine_wait - 1)
            self.assertFalse(worker.canStartBuild())
            self.assertIsNotNone(worker.quarantine_timer)

            # simulate wait to just after quarantine ends
            self.master.reactor.advance(1)
            self.assertTrue(worker.canStartBuild())
            self.assertIsNone(worker.quarantine_timer)

    async def test_worker_quarantine_reset(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # pump up the quarantine wait time
        for quarantine_wait in (10, 20, 40, 80):
            worker.putInQuarantine()
            self.assertFalse(worker.canStartBuild())
            self.assertIsNotNone(worker.quarantine_timer)
            self.master.reactor.advance(quarantine_wait)
            self.assertTrue(worker.canStartBuild())
            self.assertIsNone(worker.quarantine_timer)

        # Now get a successful build
        worker.resetQuarantine()

        # the workers quarantine period should reset back to 10
        worker.putInQuarantine()
        self.master.reactor.advance(10)
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

    async def test_worker_quarantine_whilst_quarantined(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # put worker in quarantine
        worker.putInQuarantine()
        self.assertFalse(worker.canStartBuild())
        self.assertIsNotNone(worker.quarantine_timer)

        # simulate wait for half the time, and put in quarantine again
        self.master.reactor.advance(5)
        worker.putInQuarantine()
        self.assertFalse(worker.canStartBuild())
        self.assertIsNotNone(worker.quarantine_timer)

        # simulate wait for another 5 seconds, and we should leave quarantine
        self.master.reactor.advance(5)
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # simulate wait for yet another 5 seconds, and ensure nothing changes
        self.master.reactor.advance(5)
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

    async def test_worker_quarantine_stop_timer(self) -> None:
        worker = await self.createWorker(attached=False)
        await worker.startService()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # Call stopQuarantineTimer whilst not quarantined
        worker.stopQuarantineTimer()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)

        # Call stopQuarantineTimer whilst quarantined
        worker.putInQuarantine()
        self.assertFalse(worker.canStartBuild())
        self.assertIsNotNone(worker.quarantine_timer)
        worker.stopQuarantineTimer()
        self.assertTrue(worker.canStartBuild())
        self.assertIsNone(worker.quarantine_timer)


class TestAbstractLatentWorker(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantDb=True, wantData=True)
        self.botmaster = self.master.botmaster
        await self.master.workers.disownServiceParent()
        self.workers = self.master.workers = bworkermanager.FakeWorkerManager()
        await self.workers.setServiceParent(self.master)

    async def do_test_reconfigService(
        self,
        old: AbstractLatentWorker,
        new: AbstractLatentWorker,
        existingRegistration: bool = True,
    ) -> None:
        old.parent = self.master  # type: ignore[assignment]
        if existingRegistration:
            old.registration = bworkermanager.FakeWorkerRegistration(old)  # type: ignore[assignment]
        old.missing_timer = mock.Mock(name='missing_timer')
        await old.startService()

        await old.reconfigServiceWithSibling(new)

    async def test_reconfigService(self) -> None:
        old = AbstractLatentWorker("name", "password", build_wait_timeout=10)
        new = AbstractLatentWorker("name", "password", build_wait_timeout=30)

        await self.do_test_reconfigService(old, new)

        self.assertEqual(old.build_wait_timeout, 30)
