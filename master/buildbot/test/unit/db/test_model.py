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

import sqlalchemy as sa
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.db import model
from buildbot.test.fake import fakemaster

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class DBConnector_Basic(unittest.TestCase):
    """
    Basic tests of the DBConnector class - all start with an empty DB
    """

    @defer.inlineCallbacks
    def setUp(self) -> InlineCallbacksType[None]:  # type: ignore[override]
        self.master = yield fakemaster.make_master(
            self, wantRealReactor=True, wantDb=True, auto_upgrade=False, check_version=False
        )

    @defer.inlineCallbacks
    def test_is_current_empty(self) -> InlineCallbacksType[None]:
        res = yield self.master.db.model.is_current()
        self.assertFalse(res)

    @defer.inlineCallbacks
    def test_is_current_full(self) -> InlineCallbacksType[None]:
        yield self.master.db.model.upgrade()
        res = yield self.master.db.model.is_current()
        self.assertTrue(res)

    @defer.inlineCallbacks
    def test_get_unknown_revision_empty(self) -> InlineCallbacksType[None]:
        res = yield self.master.db.model.get_unknown_revision()
        self.assertIsNone(res)

    @defer.inlineCallbacks
    def test_get_unknown_revision_older(self) -> InlineCallbacksType[None]:
        yield self.master.db.model.upgrade()
        yield self.set_revision(self.master.db.model.alembic_get_scripts().get_base())
        res = yield self.master.db.model.get_unknown_revision()
        self.assertIsNone(res)

    @defer.inlineCallbacks
    def test_upgrade_from_newer_version(self) -> InlineCallbacksType[None]:
        yield self.master.db.model.upgrade()
        yield self.set_revision('999')

        newest = self.master.db.model.alembic_get_scripts().get_current_head()
        with self.assertRaisesRegex(model.DowngradeNotSupportedError, f'(?s)999.*{newest}'):
            yield self.master.db.model.upgrade()

        def thd_get_revision(conn: sa.engine.Connection) -> str | None:
            return conn.execute(sa.text('select version_num from alembic_version')).scalar()

        revision = yield self.master.db.pool.do(thd_get_revision)
        self.assertEqual(revision, '999')

    def set_revision(self, revision: str) -> defer.Deferred[None]:
        def thd(conn: sa.engine.Connection) -> None:
            conn.execute(sa.text('update alembic_version set version_num = :r'), {'r': revision})
            conn.commit()

        return self.master.db.pool.do(thd)
