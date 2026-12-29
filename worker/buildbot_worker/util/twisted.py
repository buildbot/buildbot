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

"""Copied from buildbot.util.twisted"""

from __future__ import annotations

import inspect
from functools import wraps
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import TypeVar
from typing import Union
from typing import overload

from twisted.internet import defer
from typing_extensions import ParamSpec

if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Coroutine
    from collections.abc import Generator

    _T = TypeVar('_T')
    _P = ParamSpec('_P')

    InlineCallbacksType = Generator[Union[Any, defer.Deferred[Any]], Any, _T]


def async_to_deferred(
    fn: Callable[_P, Coroutine[Any, Any, _T]],
) -> Callable[_P, defer.Deferred[_T]]:
    @wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> defer.Deferred[_T]:
        try:
            return defer.ensureDeferred(fn(*args, **kwargs))
        except Exception as e:
            return defer.fail(e)

    return wrapper


# without the explicit overload, mypy get confused about Deferred and
# make the return type `Never`.
@overload
async def any_to_async(value: Awaitable[_T]) -> _T: ...
@overload
async def any_to_async(value: Awaitable[_T] | _T) -> _T: ...
async def any_to_async(value: Awaitable[_T] | _T) -> _T:
    if inspect.isawaitable(value):
        # defer.Deferred is awaitable too
        return await value
    return value
