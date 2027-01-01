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

import copy

from twisted.trial import unittest

from buildbot.db.users import UserModel
from buildbot.process.users import users
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin


class UsersTests(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantDb=True)
        self.test_sha = users.encrypt("cancer")

    async def verify_users(self, users: list[UserModel]) -> None:
        users_no_attrs = copy.deepcopy(users)
        for user in users_no_attrs:
            user.attributes = None

        got_users = await self.master.db.users.getUsers()
        self.assertEqual(got_users, users_no_attrs)

        for user in users:
            got_user = await self.master.db.users.getUser(user.uid)
            self.assertEqual(got_user, user)

    async def test_createUserObject_no_src(self) -> None:
        await users.createUserObject(self.master, "Tyler Durden", None)  # type: ignore[arg-type]
        got_users = await self.master.db.users.getUsers()
        self.assertEqual(got_users, [])

    async def test_createUserObject_unrecognized_src(self) -> None:
        await users.createUserObject(self.master, "Tyler Durden", 'blah')  # type: ignore[arg-type]
        got_users = await self.master.db.users.getUsers()
        self.assertEqual(got_users, [])

    async def test_createUserObject_git(self) -> None:
        await users.createUserObject(self.master, "Tyler Durden <tyler@mayhem.net>", 'git')  # type: ignore[arg-type]
        await self.verify_users([
            UserModel(
                uid=1,
                identifier='Tyler Durden <tyler@mayhem.net>',
                bb_username=None,
                bb_password=None,
                attributes={'git': 'Tyler Durden <tyler@mayhem.net>'},
            )
        ])

    async def test_createUserObject_svn(self) -> None:
        await users.createUserObject(self.master, "tdurden", 'svn')  # type: ignore[arg-type]

        await self.verify_users([
            UserModel(
                uid=1,
                identifier='tdurden',
                bb_username=None,
                bb_password=None,
                attributes={'svn': 'tdurden'},
            )
        ])

    async def test_createUserObject_hg(self) -> None:
        await users.createUserObject(self.master, "Tyler Durden <tyler@mayhem.net>", 'hg')  # type: ignore[arg-type]

        await self.verify_users([
            UserModel(
                uid=1,
                identifier='Tyler Durden <tyler@mayhem.net>',
                bb_username=None,
                bb_password=None,
                attributes={'hg': 'Tyler Durden <tyler@mayhem.net>'},
            )
        ])

    async def test_createUserObject_cvs(self) -> None:
        await users.createUserObject(self.master, "tdurden", 'cvs')  # type: ignore[arg-type]

        await self.verify_users([
            UserModel(
                uid=1,
                identifier='tdurden',
                bb_username=None,
                bb_password=None,
                attributes={'cvs': 'tdurden'},
            )
        ])

    async def test_createUserObject_darcs(self) -> None:
        await users.createUserObject(self.master, "tyler@mayhem.net", 'darcs')  # type: ignore[arg-type]

        await self.verify_users([
            UserModel(
                uid=1,
                identifier='tyler@mayhem.net',
                bb_username=None,
                bb_password=None,
                attributes={'darcs': 'tyler@mayhem.net'},
            )
        ])

    async def test_createUserObject_bzr(self) -> None:
        await users.createUserObject(self.master, "Tyler Durden", 'bzr')  # type: ignore[arg-type]

        await self.verify_users([
            UserModel(
                uid=1,
                identifier='Tyler Durden',
                bb_username=None,
                bb_password=None,
                attributes={'bzr': 'Tyler Durden'},
            )
        ])

    async def test_getUserContact_found(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.User(uid=1, identifier='tdurden'),
            fakedb.UserInfo(uid=1, attr_type='svn', attr_data='tdurden'),
            fakedb.UserInfo(uid=1, attr_type='email', attr_data='tyler@mayhem.net'),
        ])
        contact = await users.getUserContact(self.master, contact_types=['email'], uid=1)  # type: ignore[arg-type]

        self.assertEqual(contact, 'tyler@mayhem.net')

    async def test_getUserContact_key_not_found(self) -> None:
        await self.master.db.insert_test_data([
            fakedb.User(uid=1, identifier='tdurden'),
            fakedb.UserInfo(uid=1, attr_type='svn', attr_data='tdurden'),
            fakedb.UserInfo(uid=1, attr_type='email', attr_data='tyler@mayhem.net'),
        ])
        contact = await users.getUserContact(self.master, contact_types=['blargh'], uid=1)  # type: ignore[arg-type]

        self.assertEqual(contact, None)

    async def test_getUserContact_uid_not_found(self) -> None:
        contact = await users.getUserContact(self.master, contact_types=['email'], uid=1)  # type: ignore[arg-type]

        self.assertEqual(contact, None)

    def test_check_passwd(self) -> None:
        res = users.check_passwd("cancer", self.test_sha)
        self.assertEqual(res, True)
