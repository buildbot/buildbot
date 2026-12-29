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

import inspect
from functools import wraps
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import TypeVar
from typing import Union
from typing import cast
from typing import overload

from twisted.internet import defer
from twisted.internet import reactor
from twisted.python import threadpool
from typing_extensions import ParamSpec

if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Coroutine
    from collections.abc import Generator
    from collections.abc import Iterable

    from twisted.internet.interfaces import IReactorCore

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


class ThreadPool(threadpool.ThreadPool):
    # This thread pool ensures that it stops on reactor shutdown

    _stop_event = None  # if not None, then pool is running

    def start(self) -> None:
        if self._stop_event:
            return

        super().start()
        self._stop_event = cast("IReactorCore", reactor).addSystemEventTrigger(
            'during', 'shutdown', self._stop_on_shutdown
        )

    def _stop_on_shutdown(self) -> None:
        self._stop_impl(remove_trigger=False)

    def stop(self) -> None:
        self._stop_impl(remove_trigger=True)

    def _stop_impl(self, remove_trigger: bool) -> None:
        if not self._stop_event:
            return
        super().stop()
        if remove_trigger:
            cast("IReactorCore", reactor).removeSystemEventTrigger(self._stop_event)
        self._stop_event = None


async def gather(coroutines: Iterable[Coroutine[Any, Any, None]]) -> None:
    try:
        await defer.gatherResults([defer.ensureDeferred(c) for c in coroutines], consumeErrors=True)
    except defer.FirstError as e:
        e.subFailure.raiseException()
