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

import locale

from twisted.python import log
from twisted.trial import unittest

from buildbot.util import identifiers


class Tests(unittest.TestCase):
    def test_isIdentifier(self) -> None:
        os_encoding = locale.getpreferredencoding()
        try:
            '\N{SNOWMAN}'.encode(os_encoding)
        except UnicodeEncodeError as e:
            # Default encoding of Windows console is 'cp1252'
            # which cannot encode the snowman.
            raise unittest.SkipTest(
                f"Cannot encode weird unicode on this platform with {os_encoding}"
            ) from e

        good = ["linux", "Linux", "abc123", "a" * 50, '\N{SNOWMAN}']
        for g in good:
            log.msg(f'expect {g!r} to be good')
            self.assertTrue(identifiers.isIdentifier(50, g))
        bad = [
            None,
            '',
            b'linux',
            'a/b',
            "a.b.c.d",
            "a-b_c.d9",
            'spaces not allowed',
            "a" * 51,
            "123 no initial digits",
            '\N{SNOWMAN}.\N{SNOWMAN}',
        ]
        for b in bad:
            log.msg(f'expect {b!r} to be bad')
            self.assertFalse(identifiers.isIdentifier(50, b))

    def assertEqualUnicode(self, got: str, exp: str) -> None:
        self.assertTrue(isinstance(exp, str))
        self.assertEqual(got, exp)

    def test_forceIdentifier_not_a_string(self) -> None:
        with self.assertRaisesRegex(TypeError, r"^123 cannot be coerced to an identifier$"):
            identifiers.forceIdentifier(10, 123)  # type: ignore[arg-type]

    def test_forceIdentifier_already_is(self) -> None:
        self.assertEqualUnicode(identifiers.forceIdentifier(10, 'abc'), 'abc')

    def test_forceIdentifier_ascii(self) -> None:
        self.assertEqualUnicode(identifiers.forceIdentifier(10, 'abc'), 'abc')

    def test_forceIdentifier_too_long(self) -> None:
        self.assertEqualUnicode(identifiers.forceIdentifier(10, 'abcdefghijKL'), 'abcdefghij')

    def test_forceIdentifier_invalid_chars(self) -> None:
        self.assertEqualUnicode(identifiers.forceIdentifier(100, 'my log.html'), 'my_log_html')

    def test_forceIdentifier_leading_digit(self) -> None:
        self.assertEqualUnicode(
            identifiers.forceIdentifier(100, '9 pictures of cats.html'), '__pictures_of_cats_html'
        )

    def test_forceIdentifier_digits(self) -> None:
        self.assertEqualUnicode(
            identifiers.forceIdentifier(100, 'warnings(2000)'), 'warnings_2000_'
        )

    def test_incrementIdentifier_simple(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(100, 'aaa'), 'aaa_2')

    def test_incrementIdentifier_simple_way_too_long(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(3, 'aaa'), 'a_2')

    def test_incrementIdentifier_simple_too_long(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(4, 'aaa'), 'aa_2')

    def test_incrementIdentifier_single_digit(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(100, 'aaa_2'), 'aaa_3')

    def test_incrementIdentifier_add_digits(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(100, 'aaa_99'), 'aaa_100')

    def test_incrementIdentifier_add_digits_too_long(self) -> None:
        self.assertEqualUnicode(identifiers.incrementIdentifier(6, 'aaa_99'), 'aa_100')

    def test_incrementIdentifier_add_digits_out_of_space(self) -> None:
        with self.assertRaises(ValueError):
            identifiers.incrementIdentifier(6, '_99999')
