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

from twisted.trial import unittest

from buildbot.test.fake import fakemaster
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import scheduler
from buildbot.test.util.state import StateTestMixin
from buildbot.util import codebase
from buildbot.util import state

if TYPE_CHECKING:
    from buildbot.test.fake.fakemaster import FakeMaster


class FakeObject(codebase.AbsoluteSourceStampsMixin, state.StateMixin):
    name = 'fake-name'

    def __init__(
        self,
        master: FakeMaster,
        codebases: dict[str, Any],
    ) -> None:
        self.master = master
        self.codebases = codebases


class TestAbsoluteSourceStampsMixin(
    scheduler.SchedulerMixin, StateTestMixin, TestReactorMixin, unittest.TestCase
):
    codebases = {
        'a': {'repository': '', 'branch': 'master'},
        'b': {'repository': '', 'branch': 'master'},
    }

    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantDb=True, wantData=True)
        self.object = FakeObject(self.master, self.codebases)

    async def mkch(self, **kwargs: Any) -> scheduler.SchedulerMixin.FakeChange:
        ch = self.makeFakeChange(**kwargs)
        ch = await self.addFakeChange(ch)
        return ch

    async def test_getCodebaseDict(self) -> None:
        cbd = await self.object.getCodebaseDict('a')
        self.assertEqual(cbd, {'repository': '', 'branch': 'master'})

    async def test_getCodebaseDict_not_found(self) -> None:
        with self.assertRaises(KeyError):
            await self.object.getCodebaseDict('c')

    async def test_getCodebaseDict_existing(self) -> None:
        await self.set_fake_state(
            self.object,
            'lastCodebases',
            {
                'a': {
                    'repository': 'A',
                    'revision': '1234:abc',
                    'branch': 'master',
                    'lastChange': 10,
                }
            },
        )
        cbd = await self.object.getCodebaseDict('a')
        self.assertEqual(
            cbd, {'repository': 'A', 'revision': '1234:abc', 'branch': 'master', 'lastChange': 10}
        )
        cbd = await self.object.getCodebaseDict('b')
        self.assertEqual(cbd, {'repository': '', 'branch': 'master'})

    async def test_recordChange(self) -> None:
        await self.object.recordChange(
            await self.mkch(  # type: ignore[arg-type]
                codebase='a',
                repository='A',
                revision='1234:abc',
                branch='master',
                number=500,
            )
        )
        await self.assert_state_by_class(
            'fake-name',
            'FakeObject',
            lastCodebases={
                'a': {
                    'repository': 'A',
                    'revision': '1234:abc',
                    'branch': 'master',
                    'lastChange': 500,
                }
            },
        )

    async def test_recordChange_older(self) -> None:
        await self.set_fake_state(
            self.object,
            'lastCodebases',
            {
                'a': {
                    'repository': 'A',
                    'revision': '2345:bcd',
                    'branch': 'master',
                    'lastChange': 510,
                }
            },
        )
        await self.object.getCodebaseDict('a')
        await self.object.recordChange(
            await self.mkch(  # type: ignore[arg-type]
                codebase='a',
                repository='A',
                revision='1234:abc',
                branch='master',
                number=500,
            )
        )
        await self.assert_state_by_class(
            'fake-name',
            'FakeObject',
            lastCodebases={
                'a': {
                    'repository': 'A',
                    'revision': '2345:bcd',
                    'branch': 'master',
                    'lastChange': 510,
                }
            },
        )

    async def test_recordChange_newer(self) -> None:
        await self.set_fake_state(
            self.object,
            'lastCodebases',
            {
                'a': {
                    'repository': 'A',
                    'revision': '1234:abc',
                    'branch': 'master',
                    'lastChange': 490,
                }
            },
        )

        await self.object.getCodebaseDict('a')
        await self.object.recordChange(
            await self.mkch(  # type: ignore[arg-type]
                codebase='a',
                repository='A',
                revision='2345:bcd',
                branch='master',
                number=500,
            )
        )
        await self.assert_state_by_class(
            'fake-name',
            'FakeObject',
            lastCodebases={
                'a': {
                    'repository': 'A',
                    'revision': '2345:bcd',
                    'branch': 'master',
                    'lastChange': 500,
                }
            },
        )
