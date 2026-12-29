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

import datetime
import locale
import os
import sys
from typing import Any
from unittest import mock

from parameterized import parameterized
from twisted.internet import reactor
from twisted.internet import task
from twisted.trial import unittest

from buildbot import util


class formatInterval(unittest.TestCase):
    def test_zero(self) -> None:
        self.assertEqual(util.formatInterval(0), "0 secs")

    def test_seconds_singular(self) -> None:
        self.assertEqual(util.formatInterval(1), "1 secs")

    def test_seconds(self) -> None:
        self.assertEqual(util.formatInterval(7), "7 secs")

    def test_minutes_one(self) -> None:
        self.assertEqual(util.formatInterval(60), "60 secs")

    def test_minutes_over_one(self) -> None:
        self.assertEqual(util.formatInterval(61), "1 mins, 1 secs")

    def test_minutes(self) -> None:
        self.assertEqual(util.formatInterval(300), "5 mins, 0 secs")

    def test_hours_one(self) -> None:
        self.assertEqual(util.formatInterval(3600), "60 mins, 0 secs")

    def test_hours_over_one_sec(self) -> None:
        self.assertEqual(util.formatInterval(3601), "1 hrs, 1 secs")

    def test_hours_over_one_min(self) -> None:
        self.assertEqual(util.formatInterval(3660), "1 hrs, 60 secs")

    def test_hours(self) -> None:
        self.assertEqual(util.formatInterval(7200), "2 hrs, 0 secs")

    def test_mixed(self) -> None:
        self.assertEqual(util.formatInterval(7392), "2 hrs, 3 mins, 12 secs")


class TestHumanReadableDelta(unittest.TestCase):
    def test_timeDeltaToHumanReadable(self) -> None:
        """
        It will return a human readable time difference.
        """
        result = util.human_readable_delta(1, 1)
        self.assertEqual('super fast', result)

        result = util.human_readable_delta(1, 2)
        self.assertEqual('1 seconds', result)

        result = util.human_readable_delta(1, 61)
        self.assertEqual('1 minutes', result)

        result = util.human_readable_delta(1, 62)
        self.assertEqual('1 minutes, 1 seconds', result)

        result = util.human_readable_delta(1, 60 * 60 + 1)
        self.assertEqual('1 hours', result)

        result = util.human_readable_delta(1, 60 * 60 + 61)
        self.assertEqual('1 hours, 1 minutes', result)

        result = util.human_readable_delta(1, 60 * 60 + 62)
        self.assertEqual('1 hours, 1 minutes, 1 seconds', result)

        result = util.human_readable_delta(1, 24 * 60 * 60 + 1)
        self.assertEqual('1 days', result)

        result = util.human_readable_delta(1, 24 * 60 * 60 + 2)
        self.assertEqual('1 days, 1 seconds', result)


class TestFuzzyInterval(unittest.TestCase):
    def test_moment(self) -> None:
        self.assertEqual(util.fuzzyInterval(1), "a moment")

    def test_seconds(self) -> None:
        self.assertEqual(util.fuzzyInterval(17), "17 seconds")

    def test_seconds_rounded(self) -> None:
        self.assertEqual(util.fuzzyInterval(48), "50 seconds")

    def test_minute(self) -> None:
        self.assertEqual(util.fuzzyInterval(58), "a minute")

    def test_minutes(self) -> None:
        self.assertEqual(util.fuzzyInterval(3 * 60 + 24), "3 minutes")

    def test_minutes_rounded(self) -> None:
        self.assertEqual(util.fuzzyInterval(32 * 60 + 24), "30 minutes")

    def test_hour(self) -> None:
        self.assertEqual(util.fuzzyInterval(3600 + 1200), "an hour")

    def test_hours(self) -> None:
        self.assertEqual(util.fuzzyInterval(9 * 3600 - 720), "9 hours")

    def test_day(self) -> None:
        self.assertEqual(util.fuzzyInterval(32 * 3600 + 124), "a day")

    def test_days(self) -> None:
        self.assertEqual(util.fuzzyInterval((19 + 24) * 3600 + 124), "2 days")

    def test_month(self) -> None:
        self.assertEqual(util.fuzzyInterval(36 * 24 * 3600 + 124), "a month")

    def test_months(self) -> None:
        self.assertEqual(util.fuzzyInterval(86 * 24 * 3600 + 124), "3 months")

    def test_year(self) -> None:
        self.assertEqual(util.fuzzyInterval(370 * 24 * 3600), "a year")

    def test_years(self) -> None:
        self.assertEqual(util.fuzzyInterval((2 * 365 + 96) * 24 * 3600), "2 years")


class safeTranslate(unittest.TestCase):
    def test_str_good(self) -> None:
        self.assertEqual(util.safeTranslate("full"), b"full")

    def test_str_bad(self) -> None:
        self.assertEqual(util.safeTranslate("speed=slow;quality=high"), b"speed_slow_quality_high")

    def test_str_pathological(self) -> None:
        # if you needed proof this wasn't for use with sensitive data
        self.assertEqual(
            util.safeTranslate("p\ath\x01ogy"), b"p\ath\x01ogy"
        )  # bad chars still here!

    def test_unicode_good(self) -> None:
        self.assertEqual(util.safeTranslate("full"), b"full")

    def test_unicode_bad(self) -> None:
        self.assertEqual(util.safeTranslate("speed=slow;quality=high"), b"speed_slow_quality_high")

    def test_unicode_pathological(self) -> None:
        self.assertEqual(util.safeTranslate("\u0109"), b"\xc4\x89")  # yuck!


class naturalSort(unittest.TestCase):
    def test_alpha(self) -> None:
        self.assertEqual(util.naturalSort(['x', 'aa', 'ab']), ['aa', 'ab', 'x'])

    def test_numeric(self) -> None:
        self.assertEqual(
            util.naturalSort(['1', '10', '11', '2', '20']), ['1', '2', '10', '11', '20']
        )

    def test_alphanum(self) -> None:
        l1 = 'aa10ab aa1ab aa10aa f a aa3 aa30 aa3a aa30a'.split()
        l2 = 'a aa1ab aa3 aa3a aa10aa aa10ab aa30 aa30a f'.split()
        self.assertEqual(util.naturalSort(l1), l2)


class none_or_str(unittest.TestCase):
    def test_none(self) -> None:
        self.assertEqual(util.none_or_str(None), None)

    def test_str(self) -> None:
        self.assertEqual(util.none_or_str("hi"), "hi")

    def test_int(self) -> None:
        self.assertEqual(util.none_or_str(199), "199")


class TimeFunctions(unittest.TestCase):
    def test_UTC(self) -> None:
        self.assertEqual(util.UTC.utcoffset(datetime.datetime.now()), datetime.timedelta(0))
        self.assertEqual(util.UTC.dst(datetime.datetime.now()), datetime.timedelta(0))
        self.assertEqual(util.UTC.tzname(datetime.datetime.now(datetime.timezone.utc)), "UTC")

    def test_epoch2datetime(self) -> None:
        self.assertEqual(
            util.epoch2datetime(0), datetime.datetime(1970, 1, 1, 0, 0, 0, tzinfo=util.UTC)
        )
        self.assertEqual(
            util.epoch2datetime(1300000000),
            datetime.datetime(2011, 3, 13, 7, 6, 40, tzinfo=util.UTC),
        )

    def test_datetime2epoch(self) -> None:
        dt = datetime.datetime(1970, 1, 1, 0, 0, 0, tzinfo=util.UTC)
        self.assertEqual(util.datetime2epoch(dt), 0)
        dt = datetime.datetime(2011, 3, 13, 7, 6, 40, tzinfo=util.UTC)
        self.assertEqual(util.datetime2epoch(dt), 1300000000)


class DiffSets(unittest.TestCase):
    def test_empty(self) -> None:
        removed: set[Any]
        added: set[Any]
        removed, added = util.diffSets(set([]), set([]))
        self.assertEqual((removed, added), (set([]), set([])))

    def test_no_lists(self) -> None:
        removed, added = util.diffSets([1, 2], [2, 3])
        self.assertEqual((removed, added), (set([1]), set([3])))

    def test_no_overlap(self) -> None:
        removed, added = util.diffSets(set([1, 2]), set([3, 4]))
        self.assertEqual((removed, added), (set([1, 2]), set([3, 4])))

    def test_no_change(self) -> None:
        removed, added = util.diffSets(set([1, 2]), set([1, 2]))
        self.assertEqual((removed, added), (set([]), set([])))

    def test_added(self) -> None:
        removed, added = util.diffSets(set([1, 2]), set([1, 2, 3]))
        self.assertEqual((removed, added), (set([]), set([3])))

    def test_removed(self) -> None:
        removed, added = util.diffSets(set([1, 2]), set([1]))
        self.assertEqual((removed, added), (set([2]), set([])))


class MakeList(unittest.TestCase):
    def test_empty_string(self) -> None:
        self.assertEqual(util.makeList(''), [''])

    def test_None(self) -> None:
        self.assertEqual(util.makeList(None), [])

    def test_string(self) -> None:
        self.assertEqual(util.makeList('hello'), ['hello'])

    def test_unicode(self) -> None:
        self.assertEqual(util.makeList('\N{SNOWMAN}'), ['\N{SNOWMAN}'])

    def test_list(self) -> None:
        self.assertEqual(util.makeList(['a', 'b']), ['a', 'b'])

    def test_tuple(self) -> None:
        self.assertEqual(util.makeList(('a', 'b')), ['a', 'b'])

    def test_copy(self) -> None:
        input = ['a', 'b']
        output = util.makeList(input)
        input.append('c')
        self.assertEqual(output, ['a', 'b'])


class Flatten(unittest.TestCase):
    def test_simple(self) -> None:
        self.assertEqual(util.flatten([1, 2, 3]), [1, 2, 3])

    def test_deep(self) -> None:
        self.assertEqual(util.flatten([[1, 2], 3, [[4]]]), [1, 2, 3, 4])

    # def test_deeply_nested(self) -> None:
    #     self.assertEqual(util.flatten([5, [6, (7, 8)]]),
    #                      [5, 6, 7, 8])

    # def test_tuples(self) -> None:
    #     self.assertEqual(util.flatten([(1, 2), 3]), [1, 2, 3])

    def test_dict(self) -> None:
        d = {'a': [5, 6, 7], 'b': [7, 8, 9]}
        self.assertEqual(util.flatten(d), d)

    def test_string(self) -> None:
        self.assertEqual(util.flatten("abc"), "abc")


class FlattenCommand(unittest.TestCase):
    @parameterized.expand([
        ('string', 'ab cd', 'ab cd'),
        ('nested', ['ab', ['cd', ('ef', ['gh'])]], ['ab', 'cd', 'ef', 'gh']),
        (
            'obfuscated',
            ['ab', ('obfuscated', 'real', 'fake')],
            ['ab', ('obfuscated', 'real', 'fake')],
        ),
        (
            'nested_obfuscated',
            ['ab', ['cd', [('obfuscated', 'real', 'fake')]]],
            ['ab', 'cd', ('obfuscated', 'real', 'fake')],
        ),
        ('not_obfuscated', ['ab', ('obfuscated', 'cd')], ['ab', 'obfuscated', 'cd']),
    ])
    def test_flatten_command(self, name: str, command: Any, expected: Any) -> None:
        self.assertEqual(util.flatten_command(command), expected)


class Ascii2Unicode(unittest.TestCase):
    def test_unicode(self) -> None:
        rv = util.bytes2unicode('\N{SNOWMAN}', encoding='ascii')
        self.assertEqual((rv, type(rv)), ('\N{SNOWMAN}', str))

    def test_ascii(self) -> None:
        rv = util.bytes2unicode('abcd', encoding='ascii')
        self.assertEqual((rv, type(rv)), ('abcd', str))

    def test_nonascii(self) -> None:
        with self.assertRaises(UnicodeDecodeError):
            util.bytes2unicode(b'a\x85', encoding='ascii')

    def test_None(self) -> None:
        self.assertEqual(util.bytes2unicode(None, encoding='ascii'), None)

    def test_bytes2unicode(self) -> None:
        rv1 = util.bytes2unicode(b'abcd')
        rv2 = util.bytes2unicode('efgh')

        self.assertEqual(type(rv1), str)
        self.assertEqual(type(rv2), str)


class StringToBoolean(unittest.TestCase):
    def test_it(self) -> None:
        stringValues = [
            (b'on', True),
            (b'true', True),
            (b'yes', True),
            (b'1', True),
            (b'off', False),
            (b'false', False),
            (b'no', False),
            (b'0', False),
            (b'ON', True),
            (b'TRUE', True),
            (b'YES', True),
            (b'OFF', False),
            (b'FALSE', False),
            (b'NO', False),
        ]
        for s, b in stringValues:
            self.assertEqual(util.string2boolean(s), b, repr(s))

    def test_ascii(self) -> None:
        rv = util.bytes2unicode(b'abcd', encoding='ascii')
        self.assertEqual((rv, type(rv)), ('abcd', str))

    def test_nonascii(self) -> None:
        with self.assertRaises(UnicodeDecodeError):
            util.bytes2unicode(b'a\x85', encoding='ascii')

    def test_None(self) -> None:
        self.assertEqual(util.bytes2unicode(None, encoding='ascii'), None)


class AsyncSleep(unittest.TestCase):
    def test_sleep(self) -> None:
        clock = task.Clock()
        self.patch(reactor, 'callLater', clock.callLater)
        d = util.asyncSleep(2)
        self.assertFalse(d.called)
        clock.advance(1)
        self.assertFalse(d.called)
        clock.advance(1)
        self.assertTrue(d.called)


class FunctionalEnvironment(unittest.TestCase):
    def test_working_locale(self) -> None:
        environ = {'LANG': 'en_GB.UTF-8'}
        self.patch(os, 'environ', environ)
        config = mock.Mock()
        util.check_functional_environment(config)
        self.assertEqual(config.error.called, False)

    def test_broken_locale(self) -> None:
        def err() -> None:
            raise KeyError

        if sys.version_info >= (3, 11, 0):
            self.patch(locale, 'getencoding', err)
        else:
            self.patch(locale, 'getdefaultlocale', err)
        config = mock.Mock()
        util.check_functional_environment(config)
        config.error.assert_called_with(mock.ANY)


class StripUrlPassword(unittest.TestCase):
    def test_simple_url(self) -> None:
        self.assertEqual(util.stripUrlPassword('http://foo.com/bar'), 'http://foo.com/bar')

    def test_username(self) -> None:
        self.assertEqual(util.stripUrlPassword('http://d@foo.com/bar'), 'http://d@foo.com/bar')

    def test_username_with_at(self) -> None:
        self.assertEqual(
            util.stripUrlPassword('http://d@bb.net@foo.com/bar'), 'http://d%40bb.net@foo.com/bar'
        )

    def test_username_pass(self) -> None:
        self.assertEqual(
            util.stripUrlPassword('http://d:secret@foo.com/bar'), 'http://d:***@foo.com/bar'
        )

    def test_username_pass_with_at(self) -> None:
        self.assertEqual(
            util.stripUrlPassword('http://d@bb.net:scrt@foo.com/bar'),
            'http://d%40bb.net:***@foo.com/bar',
        )

    @parameterized.expand([
        ('hash', 'pa#ss'),
        ('question_mark', 'pa?ss'),
        ('slash', 'pa/ss'),
        ('bracket', 'pa]ss'),
    ])
    def test_unescaped_character_in_password(self, name: str, password: str) -> None:
        self.assertEqual(
            util.stripUrlPassword(f'postgresql://bb:{password}@example.com/buildbot'),
            'postgresql://bb:***@example.com/buildbot',
        )

    def test_sqlite_path_with_at(self) -> None:
        self.assertEqual(
            util.stripUrlPassword('sqlite:////srv/bb@host/state.sqlite'),
            'sqlite:////srv/bb@host/state.sqlite',
        )


class JoinList(unittest.TestCase):
    def test_list(self) -> None:
        self.assertEqual(util.join_list(['aa', 'bb']), 'aa bb')

    def test_tuple(self) -> None:
        self.assertEqual(
            util.join_list(('aa', 'bb')),  # type: ignore[arg-type]
            'aa bb',
        )

    def test_string(self) -> None:
        self.assertEqual(util.join_list('abc'), 'abc')

    def test_unicode(self) -> None:
        self.assertEqual(util.join_list('abc'), 'abc')

    def test_nonascii(self) -> None:
        with self.assertRaises(UnicodeDecodeError):
            util.join_list([b'\xff'])


class CommandToString(unittest.TestCase):
    def test_short_string(self) -> None:
        self.assertEqual(util.command_to_string("ab cd"), "'ab cd'")

    def test_long_string(self) -> None:
        self.assertEqual(util.command_to_string("ab cd ef"), "'ab cd ...'")

    def test_list(self) -> None:
        self.assertEqual(util.command_to_string(['ab', 'cd', 'ef']), "'ab cd ...'")

    def test_nested_list(self) -> None:
        self.assertEqual(util.command_to_string(['ab', ['cd', ['ef']]]), "'ab cd ...'")

    def test_obfuscated(self) -> None:
        self.assertEqual(
            util.command_to_string(['ab', ('obfuscated', 'real', 'fake')]), "'ab fake'"
        )

    def test_object(self) -> None:
        # this looks like a renderable
        self.assertEqual(util.command_to_string(object()), None)

    def test_list_with_objects(self) -> None:
        self.assertRegex(  # type: ignore[type-var]
            util.command_to_string(['ab', object(), 'cd']),
            r"'ab <object .*> \.\.\.'",
        )

    def test_invalid_ascii(self) -> None:
        self.assertEqual(util.command_to_string(b'a\xffc'), "'a\ufffdc'")


class TestRewrap(unittest.TestCase):
    def test_main(self) -> None:
        tests = [
            ("", "", None),
            ("\n", "\n", None),
            ("\n  ", "\n", None),
            ("  \n", "\n", None),
            ("  \n  ", "\n", None),
            (
                """
                multiline
                with
                indent
                """,
                "\nmultiline with indent",
                None,
            ),
            (
                """\
                multiline
                with
                indent

                """,
                "multiline with indent\n",
                None,
            ),
            (
                """\
                 multiline
                 with
                 indent

                 """,
                "multiline with indent\n",
                None,
            ),
            (
                """\
                multiline
                with
                indent

                  and
                   formatting
                """,
                "multiline with indent\n  and\n   formatting\n",
                None,
            ),
            (
                """\
                multiline
                with
                indent
                and wrapping

                  and
                   formatting
                """,
                "multiline with\nindent and\nwrapping\n  and\n   formatting\n",
                15,
            ),
        ]

        for text, expected, width in tests:
            self.assertEqual(util.rewrap(text, width=width), expected)


class TestMerge(unittest.TestCase):
    def test_merge(self) -> None:
        self.assertEqual(
            util.dictionary_merge({'a': {'b': 1}}, {'a': {'c': 2}}), {'a': {'b': 1, 'c': 2}}
        )

    def test_overwrite(self) -> None:
        self.assertEqual(util.dictionary_merge({'a': {'b': 1}}, {'a': 1}), {'a': 1})

    def test_overwrite2(self) -> None:
        self.assertEqual(
            util.dictionary_merge({'a': {'b': 1, 'c': 2}}, {'a': {'b': [1, 2, 3]}}),
            {'a': {'b': [1, 2, 3], 'c': 2}},
        )
