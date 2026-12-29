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
from typing import TYPE_CHECKING
from typing import Any
from typing import Literal

from twisted.internet import defer
from twisted.python import log

from buildbot import config
from buildbot.process import buildstep
from buildbot.process import results
from buildbot.util import is_obfuscated

if TYPE_CHECKING:
    from typing_extensions import TypeIs

    from buildbot.util.twisted import InlineCallbacksType


def _is_valid_argument(arg: Any) -> TypeIs[str | tuple[Literal['obfuscated'], str, str]]:
    return isinstance(arg, str) or (is_obfuscated(arg) and all(isinstance(v, str) for v in arg))


class ShellArg(results.ResultComputingConfigMixin):
    publicAttributes = [*results.ResultComputingConfigMixin.resultConfig, "command", "logname"]

    def __init__(self, command: Any = None, logname: str | None = None, **kwargs: Any) -> None:
        name = self.__class__.__name__
        if command is None:
            config.error(f"the 'command' parameter of {name} must not be None")
        self.command = command

        self.logname = logname

        for k, v in kwargs.items():
            if k not in self.resultConfig:
                config.error(f"the parameter '{k}' is not handled by ShellArg")
            setattr(self, k, v)
        # we don't validate anything yet as we can have renderables.

    def validateAttributes(self) -> None:
        # errors are logged, and rendered arguments may contain secrets: never show their values
        if not isinstance(self.command, (str, list)):
            config.error(f"command must be a string or a list, not {type(self.command).__name__}")
        # only make the check if we have a list
        if isinstance(self.command, list):
            invalid = [
                f"{type(arg).__name__} at index {i}"
                for i, arg in enumerate(self.command)
                if not _is_valid_argument(arg)
            ]
            if invalid:
                config.error(
                    "command must only have strings or ('obfuscated', str, str) tuples in it, "
                    f"got {', '.join(invalid)}"
                )
        runConfParams = [(p_attr, getattr(self, p_attr)) for p_attr in self.resultConfig]
        not_bool = [
            f"{p_attr} is {type(p_val).__name__}"
            for (p_attr, p_val) in runConfParams
            if not isinstance(p_val, bool)
        ]
        if not_bool:
            config.error(f"result parameters must be booleans: {', '.join(not_bool)}")

    @defer.inlineCallbacks
    def getRenderingFor(self, build: Any) -> InlineCallbacksType[ShellArg]:
        rv = copy.copy(self)
        for p_attr in self.publicAttributes:
            res = yield build.render(getattr(self, p_attr))
            setattr(rv, p_attr, res)
        return rv


class ShellSequence(buildstep.ShellMixin, buildstep.BuildStep):
    last_command = None
    renderables = ['commands']

    def __init__(self, commands: list[Any] | None = None, **kwargs: Any) -> None:
        self.commands = commands
        kwargs = self.setupShellMixin(kwargs, prohibitArgs=['command'])
        super().__init__(**kwargs)

    def shouldRunTheCommand(self, cmd: Any) -> bool:
        return bool(cmd)

    def getFinalState(self) -> Any:
        return self.describe(True)  # type: ignore[attr-defined]

    @defer.inlineCallbacks
    def runShellSequence(self, commands: list[Any] | None) -> InlineCallbacksType[int]:
        terminate = False
        if commands is None:
            log.msg("After rendering, ShellSequence `commands` is None")
            return results.EXCEPTION
        overall_result = results.SUCCESS
        for arg in commands:
            if not isinstance(arg, ShellArg):
                log.msg(
                    "After rendering, ShellSequence `commands` list "
                    "contains something that is not a ShellArg"
                )
                return results.EXCEPTION
            try:
                arg.validateAttributes()
            except config.ConfigErrors as e:
                log.msg(f"After rendering, ShellSequence `commands` is invalid: {e}")
                return results.EXCEPTION

            # handle the command from the arg
            command = arg.command
            if not self.shouldRunTheCommand(command):
                continue

            # keep the command around so we can describe it
            self.last_command = command

            cmd = yield self.makeRemoteShellCommand(command=command, stdioLogName=arg.logname)  # type: ignore[arg-type]
            yield self.runCommand(cmd)
            overall_result, terminate = results.computeResultAndTermination(  # type: ignore[assignment]
                arg, cmd.results(), overall_result
            )
            if terminate:
                break
        return overall_result

    def run(self) -> defer.Deferred[int]:
        return self.runShellSequence(self.commands)
