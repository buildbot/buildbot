# Copyright Buildbot Team Members
#
# Permission is hereby granted, free of charge, to any person obtaining
# a copy of this software and associated documentation files (the
# "Software"), to deal in the Software without restriction, including
# without limitation the rights to use, copy, modify, merge, publish,
# distribute, sublicense, and/or sell copies of the Software, and to
# permit persons to whom the Software is furnished to do so, subject to
# the following conditions:
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
# LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
# OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
# WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

from __future__ import annotations

from typing import TYPE_CHECKING

from twisted.internet import defer
from twisted.python.failure import Failure
from twisted.trial import unittest

from buildbot.util import Notifier

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class TestException(Exception):
    """
    An exception thrown in tests.
    """


class Tests(unittest.TestCase):
    def test_wait(self) -> None:
        """
        Calling `Notifier.wait` returns a deferred that hasn't fired.
        """
        n: Notifier[object] = Notifier()
        self.assertNoResult(n.wait())

    def test_notify_no_waiters(self) -> None:
        """
        Calling `Notifier.notify` when there are no waiters does not
        raise.
        """
        n: Notifier[object] = Notifier()
        n.notify(object())
        # Does not raise.

    @defer.inlineCallbacks
    def test_notify_multiple_waiters(self) -> InlineCallbacksType[None]:
        """
        If there all multiple waiters, `Notifier.notify` fires all
        the deferreds with the same value.
        """
        value = object()
        n: Notifier[object] = Notifier()
        ds = [n.wait(), n.wait()]
        n.notify(value)

        self.assertEqual((yield ds[0]), value)
        self.assertEqual((yield ds[1]), value)

    @defer.inlineCallbacks
    def test_new_waiters_not_notified(self) -> InlineCallbacksType[None]:
        """
        If a new waiter is added while notifying, it won't be
        notified until the next notification.
        """
        value = object()
        n: Notifier[object] = Notifier()
        box = []

        def add_new_waiter(_: object) -> None:
            box.append(n.wait())

        _ = n.wait().addCallback(add_new_waiter)
        n.notify(object())
        self.assertNoResult(box[0])
        n.notify(value)
        self.assertEqual(
            (yield box[0]),
            value,
        )

    @defer.inlineCallbacks
    def test_notify_failure(self) -> InlineCallbacksType[None]:
        """
        If a failure is passed to `Notifier.notify` then the waiters
        are errback'd.
        """
        n: Notifier[object] = Notifier()
        d = n.wait()
        n.notify(Failure(TestException()))
        with self.assertRaises(TestException):
            yield d

    def test_nonzero_waiters(self) -> None:
        """
        If there are waiters, ``Notifier`` evaluates as `True`.
        """
        n: Notifier[object] = Notifier()
        _ = n.wait()
        self.assertTrue(n)

    def test_nonzero_no_waiters(self) -> None:
        """
        If there no waiters, ``Notifier`` evaluates as `False`.
        """
        n: Notifier[object] = Notifier()
        self.assertFalse(n)

    def test_nonzero_cleared_waiters(self) -> None:
        """
        After notifying waiters, ``Notifier`` evaluates as `False`.
        """
        n: Notifier[object] = Notifier()
        _ = n.wait()
        n.notify(object())
        self.assertFalse(n)
