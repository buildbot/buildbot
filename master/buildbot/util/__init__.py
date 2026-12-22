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

import calendar
import datetime
import itertools
import json
import locale
import re
import sys
import textwrap
import time
from typing import TYPE_CHECKING
from typing import Any
from typing import ClassVar
from typing import Literal
from typing import cast
from typing import overload
from urllib.parse import urlsplit
from urllib.parse import urlunsplit

import dateutil.tz
from twisted.python import reflect
from typing_extensions import ParamSpec
from typing_extensions import TypeIs
from zope.interface import implementer

from buildbot.interfaces import IConfigured
from buildbot.util.giturlparse import giturlparse
from buildbot.util.misc import deferredLocked

from ._notifier import Notifier

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Mapping
    from collections.abc import MutableMapping
    from collections.abc import Sequence
    from typing import Callable
    from typing import ClassVar
    from typing import TypeVar

    from twisted.internet.defer import Deferred
    from twisted.internet.interfaces import IReactorCore
    from twisted.internet.interfaces import IReactorTime
    from twisted.python.failure import Failure

    _T = TypeVar('_T')
    _P = ParamSpec('_P')


def naturalSort(array: Sequence[str]) -> list[str]:
    array = array[:]

    def try_int(s: str | bytes) -> int | str | bytes:
        try:
            return int(s)
        except ValueError:
            return s

    def key_func(item: str) -> list[int | str | bytes]:
        return [try_int(s) for s in re.split(r'(\d+)', item)]

    # prepend integer keys to each element, sort them, then strip the keys
    keyed_array = sorted([(key_func(i), i) for i in array])
    array = [i[1] for i in keyed_array]
    return array


def flattened_iterator(
    l: Iterable[Any], types: tuple[type[Iterable[Any]], ...] = (list, tuple)
) -> Iterator[Any]:
    """
    Generator for a list/tuple that potentially contains nested/lists/tuples of arbitrary nesting
    that returns every individual non-list/tuple element.  In other words,
    # [(5, 6, [8, 3]), 2, [2, 1, (3, 4)]] will yield 5, 6, 8, 3, 2, 2, 1, 3, 4

    This is safe to call on something not a list/tuple - the original input is yielded.
    """
    if not isinstance(l, types):
        yield l
        return

    for element in l:
        yield from flattened_iterator(element, types)


def flatten(l: Iterable[Any], types: tuple[type[Iterable[Any]], ...] = (list,)) -> Iterable[Any]:
    """
    Given a list/tuple that potentially contains nested lists/tuples of arbitrary nesting,
    flatten into a single dimension.  In other words, turn [(5, 6, [8, 3]), 2, [2, 1, (3, 4)]]
    into [5, 6, 8, 3, 2, 2, 1, 3, 4]

    This is safe to call on something not a list/tuple - the original input is returned as a list
    """
    # For backwards compatibility, this returned a list, not an iterable.
    # Changing to return an iterable could break things.
    if not isinstance(l, types):
        return l
    return list(flattened_iterator(l, types))


def is_obfuscated(arg: Any) -> TypeIs[tuple[Literal['obfuscated'], Any, Any]]:
    """Whether a command argument has the form ('obfuscated', real, fake)"""
    return isinstance(arg, tuple) and len(arg) == 3 and arg[0] == 'obfuscated'


def flatten_command(command: Any) -> Any:
    """Flatten nested lists/tuples of a command, keeping obfuscated arguments intact"""
    if not isinstance(command, (list, tuple)):
        return command

    args: list[Any] = []
    for arg in command:
        if isinstance(arg, (list, tuple)) and not is_obfuscated(arg):
            args.extend(flatten_command(arg))
        else:
            args.append(arg)
    return args


def now(_reactor: IReactorTime | None = None) -> float:
    if _reactor and hasattr(_reactor, "seconds"):
        return _reactor.seconds()
    return time.time()


def formatInterval(eta: int) -> str:
    eta_parts = []
    if eta > 3600:
        eta_parts.append(f"{eta // 3600} hrs")
        eta %= 3600
    if eta > 60:
        eta_parts.append(f"{eta // 60} mins")
        eta %= 60
    eta_parts.append(f"{eta} secs")
    return ", ".join(eta_parts)


def fuzzyInterval(seconds: int) -> str:
    """
    Convert time interval specified in seconds into fuzzy, human-readable form
    """
    if seconds <= 1:
        return "a moment"
    if seconds < 20:
        return f"{seconds} seconds".format(seconds)
    if seconds < 55:
        return f"{round(seconds / 10.0) * 10} seconds"
    minutes = round(seconds / 60.0)
    if minutes == 1:
        return "a minute"
    if minutes < 20:
        return f"{minutes} minutes"
    if minutes < 55:
        return f"{round(minutes / 10.0) * 10} minutes"
    hours = round(minutes / 60.0)
    if hours == 1:
        return "an hour"
    if hours < 24:
        return f"{hours} hours"
    days = (hours + 6) // 24
    if days == 1:
        return "a day"
    if days < 30:
        return f"{days} days"
    months = int((days + 10) / 30.5)
    if months == 1:
        return "a month"
    if months < 12:
        return f"{months} months"
    years = round(days / 365.25)
    if years == 1:
        return "a year"
    return f"{years} years"


@implementer(IConfigured)
class ComparableMixin:
    compare_attrs: ClassVar[Sequence[str]] = ()

    class _None:
        pass

    def __hash__(self) -> int:
        compare_attrs: list[str] = []
        reflect.accumulateClassList(self.__class__, 'compare_attrs', compare_attrs)

        alist = [self.__class__] + [getattr(self, name, self._None) for name in compare_attrs]
        return hash(tuple(map(str, alist)))

    def _cmp_common(
        self, them: object
    ) -> tuple[Literal[True], list[Any], list[Any]] | tuple[Literal[False], None, None]:
        if type(self) is not type(them):
            return (False, None, None)

        if self.__class__ != them.__class__:
            return (False, None, None)

        compare_attrs: list[str] = []
        reflect.accumulateClassList(self.__class__, 'compare_attrs', compare_attrs)

        self_list: list[Any] = [getattr(self, name, self._None) for name in compare_attrs]
        them_list: list[Any] = [getattr(them, name, self._None) for name in compare_attrs]
        return (True, self_list, them_list)

    def __eq__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return False
        return self_list == them_list

    @staticmethod
    def isEquivalent(us: object, them: object) -> bool:
        if isinstance(them, ComparableMixin):
            them, us = us, them
        if isinstance(us, ComparableMixin):
            (isComparable, us_list, them_list) = us._cmp_common(them)
            if not isComparable:
                return False
            assert us_list is not None and them_list is not None
            return all(ComparableMixin.isEquivalent(v, them_list[i]) for i, v in enumerate(us_list))
        return us == them

    def __ne__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return True
        return self_list != them_list

    def __lt__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return False
        assert self_list is not None and them_list is not None
        return self_list < them_list

    def __le__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return False
        assert self_list is not None and them_list is not None
        return self_list <= them_list

    def __gt__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return False
        assert self_list is not None and them_list is not None
        return self_list > them_list

    def __ge__(self, them: object) -> bool:
        (isComparable, self_list, them_list) = self._cmp_common(them)
        if not isComparable:
            return False
        assert self_list is not None and them_list is not None
        return self_list >= them_list

    def getConfigDict(self) -> dict[str, Any]:
        compare_attrs: list[str] = []
        reflect.accumulateClassList(self.__class__, 'compare_attrs', compare_attrs)
        return {
            k: getattr(self, k)
            for k in compare_attrs
            if hasattr(self, k) and k not in ("passwd", "password")
        }


def diffSets(old: Iterable[_T], new: Iterable[_T]) -> tuple[set[_T], set[_T]]:
    if not isinstance(old, set):
        old = set(old)
    if not isinstance(new, set):
        new = set(new)
    return old - new, new - old


# Remove potentially harmful characters from builder name if it is to be
# used as the build dir.
badchars_map = bytes.maketrans(
    b"\t !#$%&'()*+,./:;<=>?@[\\]^{|}~", b"______________________________"
)


def safeTranslate(s: str | bytes) -> bytes:
    if isinstance(s, str):
        s = s.encode('utf8')
    return s.translate(badchars_map)


def none_or_str(x: Any) -> str | None:
    if x is not None and not isinstance(x, str):
        return str(x)
    return x


@overload
def unicode2bytes(x: str, encoding: str = 'utf-8', errors: str = 'strict') -> bytes: ...


@overload
def unicode2bytes(x: _T, encoding: str = 'utf-8', errors: str = 'strict') -> _T: ...


def unicode2bytes(x: Any, encoding: str = 'utf-8', errors: str = 'strict') -> Any:
    if isinstance(x, str):
        x = x.encode(encoding, errors)
    return x


@overload
def bytes2unicode(x: None, encoding: str = 'utf-8', errors: str = 'strict') -> None: ...


@overload
def bytes2unicode(x: bytes | str, encoding: str = 'utf-8', errors: str = 'strict') -> str: ...


def bytes2unicode(
    x: str | bytes | None, encoding: str = 'utf-8', errors: str = 'strict'
) -> str | None:
    if isinstance(x, (str, type(None))):
        return x
    return str(x, encoding, errors)


_hush_pyflakes = [json]


def toJson(obj: Any) -> int | None:
    if isinstance(obj, datetime.datetime):
        return datetime2epoch(obj)
    return None


# changes and schedulers consider None to be a legitimate name for a branch,
# which makes default function keyword arguments hard to handle.  This value
# is always false.


class _NotABranch:
    def __bool__(self) -> bool:
        return False


NotABranch = _NotABranch()

# time-handling methods

# this used to be a custom class; now it's just an instance of dateutil's class
UTC = dateutil.tz.tzutc()


@overload
def epoch2datetime(epoch: float) -> datetime.datetime: ...
@overload
def epoch2datetime(epoch: None) -> None: ...


def epoch2datetime(epoch: float | None) -> datetime.datetime | None:
    """Convert a UNIX epoch time to a datetime object, in the UTC timezone"""
    if epoch is not None:
        return datetime.datetime.fromtimestamp(epoch, tz=UTC)
    return None


@overload
def datetime2epoch(dt: datetime.datetime) -> int: ...


@overload
def datetime2epoch(dt: None) -> None: ...


def datetime2epoch(dt: datetime.datetime | None) -> int | None:
    """Convert a non-naive datetime object to a UNIX epoch timestamp"""
    if dt is not None:
        return calendar.timegm(dt.utctimetuple())
    return None


# TODO: maybe "merge" with formatInterval?
def human_readable_delta(start: float, end: float) -> str:
    """
    Return a string of human readable time delta.
    """
    start_date = datetime.datetime.fromtimestamp(start)
    end_date = datetime.datetime.fromtimestamp(end)
    delta = end_date - start_date

    result = []
    if delta.days > 0:
        result.append(f'{delta.days} days')
    if delta.seconds > 0:
        hours = int(delta.seconds / 3600)
        if hours > 0:
            result.append(f'{hours} hours')
        minutes = int((delta.seconds - hours * 3600) / 60)
        if minutes:
            result.append(f'{minutes} minutes')
        seconds = delta.seconds % 60
        if seconds > 0:
            result.append(f'{seconds} seconds')

    if result:
        return ', '.join(result)
    return 'super fast'


@overload
def makeList(input: str) -> list[str]: ...


@overload
def makeList(input: Iterable[_T] | None) -> list[_T]: ...


def makeList(input: Iterable[_T] | str | None) -> list[_T] | list[str]:
    if isinstance(input, str):
        return [input]
    elif input is None:
        return []
    return list(input)


def in_reactor(f: Callable[_P, _T]) -> Callable[_P, Any]:
    """decorate a function by running it with maybeDeferred in a reactor"""

    def wrap(*args: _P.args, **kwargs: _P.kwargs) -> Any:
        from twisted.internet import defer  # noqa: PLC0415
        from twisted.internet import reactor  # noqa: PLC0415

        _reactor = cast("IReactorCore", reactor)

        result: list[_T | Failure] = []

        def _async() -> None:
            d = defer.maybeDeferred(f, *args, **kwargs)

            @d.addErrback
            def eb(f: Failure) -> None:
                f.printTraceback(file=sys.stderr)

            @d.addBoth
            def do_stop(r: _T | Failure) -> None:
                result.append(r)
                _reactor.stop()

        _reactor.callWhenRunning(_async)
        _reactor.run()
        return result[0]

    wrap.__doc__ = f.__doc__
    wrap.__name__ = f.__name__
    # for tests
    wrap._orig = f  # type: ignore[attr-defined]
    return wrap


def string2boolean(str: bytes) -> bool:
    return {
        b'on': True,
        b'true': True,
        b'yes': True,
        b'1': True,
        b'off': False,
        b'false': False,
        b'no': False,
        b'0': False,
    }[str.lower()]


def asyncSleep(delay: float, reactor: IReactorTime | None = None) -> Deferred[None]:
    from twisted.internet import defer  # noqa: PLC0415
    from twisted.internet import reactor as internet_reactor  # noqa: PLC0415

    if reactor is None:
        reactor = cast("IReactorTime", internet_reactor)

    d: Deferred[None] = defer.Deferred()
    reactor.callLater(delay, d.callback, None)
    return d


def check_functional_environment(config: Any) -> None:
    try:
        if sys.version_info >= (3, 11):
            locale.getencoding()
        else:
            locale.getdefaultlocale()
    except (KeyError, ValueError) as e:
        config.error(
            "\n".join([
                "Your environment has incorrect locale settings. This means python cannot handle "
                "strings safely.",
                " Please check 'LANG', 'LC_CTYPE', 'LC_ALL' and 'LANGUAGE'"
                " are either unset or set to a valid locale.",
                str(e),
            ])
        )


_netloc_url_re = re.compile(r':[^@]*@')


def stripUrlPassword(url: str) -> str:
    parts = list(urlsplit(url))
    parts[1] = _netloc_url_re.sub(':xxxx@', parts[1])
    return urlunsplit(parts)


@overload
def join_list(maybeList: None) -> None: ...


@overload
def join_list(maybeList: str | bytes | list[str | bytes] | tuple[str | bytes]) -> str: ...


# TODO(tdesveaux): This should take an Iterable[str | bytes] and test with iter()
def join_list(maybeList: str | bytes | list[str | bytes] | tuple[str | bytes] | None) -> str | None:
    if isinstance(maybeList, (list, tuple)):
        return ' '.join(bytes2unicode(s) for s in maybeList)
    return bytes2unicode(maybeList)


def command_to_string(command: Any) -> str | None:
    words = command
    if isinstance(words, (bytes, str)):
        words = words.split()

    try:
        len(words)
    except TypeError:
        # WithProperties and Property don't have __len__
        return None

    # flatten any nested lists
    words = flatten_command(words)

    stringWords = []
    for w in words:
        if is_obfuscated(w):
            w = w[2]
        if isinstance(w, (bytes, str)):
            # If command was bytes, be gentle in
            # trying to covert it.
            w = bytes2unicode(w, errors="replace")
            stringWords.append(w)
        else:
            stringWords.append(repr(w))
    words = stringWords

    if not words:
        return None
    if len(words) < 3:
        rv = f"'{' '.join(words)}'"
    else:
        rv = f"'{' '.join(words[:2])} ...'"

    return rv


def rewrap(text: str, width: int | None = None) -> str:
    """
    Rewrap text for output to the console.

    Removes common indentation and rewraps paragraphs according to the console
    width.

    Line feeds between paragraphs preserved.
    Formatting of paragraphs that starts with additional indentation
    preserved.
    """

    if width is None:
        width = 80

    # Remove common indentation.
    text = textwrap.dedent(text)

    def needs_wrapping(line: str) -> bool:
        # Line always non-empty.
        return not line[0].isspace()

    # Split text by lines and group lines that comprise paragraphs.
    wrapped_text = ""
    for do_wrap, lines in itertools.groupby(text.splitlines(True), key=needs_wrapping):
        paragraph = ''.join(lines)

        if do_wrap:
            paragraph = textwrap.fill(paragraph, width)

        wrapped_text += paragraph

    return wrapped_text


def dictionary_merge(a: MutableMapping[Any, Any], b: Mapping[Any, Any]) -> MutableMapping[Any, Any]:
    """merges dictionary b into a
    Like dict.update, but recursive
    """
    for key, value in b.items():
        if key in a and isinstance(a[key], dict) and isinstance(value, dict):
            dictionary_merge(a[key], value)
            continue
        a[key] = value
    return a


__all__ = [
    'UTC',
    'ComparableMixin',
    'NotABranch',
    'Notifier',
    'check_functional_environment',
    'deferredLocked',
    'diffSets',
    'formatInterval',
    "giturlparse",
    'human_readable_delta',
    'in_reactor',
    'makeList',
    'naturalSort',
    'none_or_str',
    'now',
    'rewrap',
    'safeTranslate',
    'string2boolean',
]
