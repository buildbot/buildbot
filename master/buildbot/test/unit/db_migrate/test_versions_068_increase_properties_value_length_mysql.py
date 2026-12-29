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
from sqlalchemy.dialects import mysql
from twisted.trial import unittest

from buildbot.test.util import migration
from buildbot.util import sautils

if TYPE_CHECKING:
    from twisted.internet.defer import Deferred


class Migration(migration.MigrateTestMixin, unittest.TestCase):
    # (table, id column, name column, value column, extra columns)
    PROPERTY_TABLES = (
        ('build_properties', 'buildid', 'name', 'value', ('source',)),
        ('buildset_properties', 'buildsetid', 'property_name', 'property_value', ()),
        ('change_properties', 'changeid', 'property_name', 'property_value', ()),
    )

    def setUp(self) -> Deferred[None]:  # type: ignore[override]
        return self.setUpMigrateTest()

    def test_update(self) -> Deferred[None]:
        def setup_thd(conn: sa.Connection) -> None:
            metadata = sa.MetaData()

            # Foreign keys are omitted for the purposes of the migration test.
            for table_name, id_column, name_column, value_column, extra in self.PROPERTY_TABLES:
                table = sautils.Table(
                    table_name,
                    metadata,
                    sa.Column(id_column, sa.Integer, nullable=False),
                    sa.Column(name_column, sa.String(256), nullable=False),
                    sa.Column(value_column, sa.Text, nullable=False),
                    *(sa.Column(column, sa.String(256), nullable=False) for column in extra),
                )
                table.create(bind=conn)
                conn.execute(
                    table.insert().values({
                        id_column: 1,
                        name_column: 'prop',
                        value_column: '["ok", "test"]',
                        **dict.fromkeys(extra, 'test'),
                    })
                )
            conn.commit()

        def verify_thd(conn: sa.Connection) -> None:
            metadata = sa.MetaData()

            for table_name, _, name_column, value_column, _ in self.PROPERTY_TABLES:
                table = sautils.Table(table_name, metadata, autoload_with=conn)

                if conn.dialect.name == 'mysql':
                    self.assertIsInstance(table.c[value_column].type, mysql.LONGTEXT, table_name)
                self.assertFalse(table.c[value_column].nullable, table_name)

                rows = conn.execute(
                    sa.select(table.c[name_column], table.c[value_column])
                ).fetchall()
                self.assertEqual(rows, [('prop', '["ok", "test"]')], table_name)

        return self.do_test_migration('067', '068', setup_thd, verify_thd)
