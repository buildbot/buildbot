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

import os
from unittest import mock

import sqlalchemy as sa
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.config.master import MasterConfig
from buildbot.db import connector
from buildbot.db import exceptions
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import logging


class TestDBConnector(TestReactorMixin, logging.LoggingMixin, unittest.TestCase):
    """
    Basic tests of the DBConnector class - all start with an empty DB
    """

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()

        self.master = await fakemaster.make_master(
            self, wantDb=True, auto_upgrade=False, check_version=False
        )
        self.master.config = MasterConfig()
        assert self.master.db.configured_db_config is not None
        self.db_url = self.master.db.configured_db_config.db_url
        await self.master.db._shutdown()
        self.db = connector.DBConnector(os.path.abspath('basedir'))
        await self.db.set_master(self.master)  # type: ignore[arg-type]

        async def cleanup() -> None:
            if self.db.pool is not None:
                await self.db.pool.stop()

        self.addCleanup(cleanup)

    async def startService(self, check_version: bool = False) -> None:
        self.master.config.db.db_url = self.db_url
        await self.db.setup(check_version=check_version)
        await self.db.startService()
        await self.db.reconfigServiceWithBuildbotConfig(self.master.config)

    # tests
    async def test_doCleanup_service(self) -> None:
        await self.startService()

        self.assertTrue(self.db.cleanup_timer.running)

    async def test_setup_check_version_newer(self) -> None:
        self.setUpLogging()
        db_url = 'sqlite:///' + os.path.abspath(self.mktemp())
        self.db_url = db_url
        engine = sa.create_engine(db_url)
        with engine.begin() as conn:
            conn.execute(sa.text('create table alembic_version (version_num varchar(32))'))
            conn.execute(sa.text("insert into alembic_version values ('999')"))
        engine.dispose()
        newest = self.db.model.alembic_get_scripts().get_current_head()
        with self.assertRaisesRegex(exceptions.DatabaseNotReadyError, f'(?s)999.*{newest}'):
            await self.startService(check_version=True)
        self.assertLogged('999')
        self.assertNotLogged('upgrade-master')

    def test_doCleanup_unconfigured(self) -> None:
        self.db.changes.pruneChanges = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]
        self.db._doCleanup()
        self.assertFalse(self.db.changes.pruneChanges.called)

    async def test_doCleanup_configured(self) -> None:
        self.db.changes.pruneChanges = mock.Mock(return_value=defer.succeed(None))  # type: ignore[method-assign]
        await self.startService()

        self.db._doCleanup()
        self.assertTrue(self.db.changes.pruneChanges.called)

    async def test_setup_check_version_bad(self) -> None:
        if self.db_url == 'sqlite://':
            raise unittest.SkipTest('sqlite in-memory model is always upgraded at connection')
        with self.assertRaises(exceptions.DatabaseNotReadyError):
            await self.startService(check_version=True)

    async def test_setup_check_version_good(self) -> None:
        self.db.model.is_current = lambda: defer.succeed(True)  # type: ignore[method-assign]
        await self.startService(check_version=True)
