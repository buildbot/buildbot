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

import sqlalchemy as sa
from twisted.trial import unittest

from buildbot.db import model
from buildbot.test.fake import fakemaster


class DBConnector_Basic(unittest.TestCase):
    """
    Basic tests of the DBConnector class - all start with an empty DB
    """

    async def setUp(self) -> None:  # type: ignore[override]
        self.master = await fakemaster.make_master(
            self, wantRealReactor=True, wantDb=True, auto_upgrade=False, check_version=False
        )

    async def test_is_current_empty(self) -> None:
        res = await self.master.db.model.is_current()
        self.assertFalse(res)

    async def test_is_current_full(self) -> None:
        await self.master.db.model.upgrade()
        res = await self.master.db.model.is_current()
        self.assertTrue(res)

    async def test_check_revision_known_empty(self) -> None:
        await self.master.db.model._check_revision_known()

    async def test_check_revision_known_older(self) -> None:
        await self.master.db.model.upgrade()
        oldest = self.master.db.model.alembic_get_scripts().get_base()
        assert oldest is not None
        await self.set_revision(oldest)
        await self.master.db.model._check_revision_known()

    async def test_upgrade_from_newer_version(self) -> None:
        await self.master.db.model.upgrade()
        await self.set_revision('999')

        newest = self.master.db.model.alembic_get_scripts().get_current_head()
        with self.assertRaisesRegex(model.DowngradeNotSupportedError, f'(?s)999.*{newest}'):
            await self.master.db.model.upgrade()

        def thd_get_revision(conn: sa.engine.Connection) -> str | None:
            return conn.execute(sa.text('select version_num from alembic_version')).scalar()

        revision = await self.master.db.pool.do(thd_get_revision)
        self.assertEqual(revision, '999')

    async def set_revision(self, revision: str) -> None:
        def thd(conn: sa.engine.Connection) -> None:
            conn.execute(sa.text('update alembic_version set version_num = :r'), {'r': revision})
            conn.commit()

        await self.master.db.pool.do(thd)
