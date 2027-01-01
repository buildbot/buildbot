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

import os
import re
import tempfile
from typing import TYPE_CHECKING
from typing import Any

from twisted.internet import defer
from twisted.internet import threads

from buildbot import config
from buildbot.process import buildstep
from buildbot.process import logobserver
from buildbot.process import remotetransfer

# for existing configurations that import WithProperties from here.  We like
# to move this class around just to keep our readers guessing.
from buildbot.process.properties import WithProperties
from buildbot.process.results import CANCELLED
from buildbot.process.results import FAILURE
from buildbot.process.results import SUCCESS
from buildbot.process.results import WARNINGS
from buildbot.process.results import statusToString
from buildbot.process.results import worst_status
from buildbot.steps.worker import CompositeStepMixin
from buildbot.util import join_list

if TYPE_CHECKING:
    from collections.abc import Sequence

    from buildbot.interfaces import IMaybeRenderableType
    from buildbot.util.twisted import InlineCallbacksType

_hush_pyflakes = [
    WithProperties,
]
del _hush_pyflakes


class TreeSize(buildstep.ShellMixin, buildstep.BuildStep):
    name = "treesize"
    command = ["du", "-s", "-k", "."]
    description = ["measuring", "tree", "size"]

    def __init__(self, **kwargs: Any) -> None:
        kwargs = self.setupShellMixin(kwargs)
        super().__init__(**kwargs)
        self.observer = logobserver.BufferLogObserver(wantStdout=True, wantStderr=True)
        self.addLogObserver('stdio', self.observer)

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        cmd = yield self.makeRemoteShellCommand()

        yield self.runCommand(cmd)

        stdio_log = yield self.getLog('stdio')
        yield stdio_log.finish()

        out = self.observer.getStdout()
        m = re.search(r'^(\d+)', out)

        kib = None
        if m:
            kib = int(m.group(1))
            self.setProperty("tree-size-KiB", kib, "treesize")
            self.descriptionDone = f"treesize {kib} KiB"
        else:
            self.descriptionDone = "treesize unknown"

        if cmd.didFail():
            return FAILURE
        if kib is None:
            return WARNINGS  # not sure how 'du' could fail, but whatever
        return SUCCESS


class SetPropertyFromCommand(buildstep.ShellMixin, buildstep.BuildStep):
    name = "setproperty"
    renderables = ['property']

    def __init__(
        self,
        property: str | None = None,
        extract_fn: Any = None,
        strip: bool = True,
        includeStdout: bool = True,
        includeStderr: bool = False,
        **kwargs: Any,
    ) -> None:
        kwargs = self.setupShellMixin(kwargs)

        self.property = property
        self.extract_fn = extract_fn
        self.strip = strip
        self.includeStdout = includeStdout
        self.includeStderr = includeStderr

        if not (property is not None) ^ (extract_fn is not None):
            config.error("Exactly one of property and extract_fn must be set")

        super().__init__(**kwargs)

        if self.extract_fn:
            self.includeStderr = True

        self.observer = logobserver.BufferLogObserver(
            wantStdout=self.includeStdout, wantStderr=self.includeStderr
        )
        self.addLogObserver('stdio', self.observer)

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        cmd = yield self.makeRemoteShellCommand()

        yield self.runCommand(cmd)

        stdio_log = yield self.getLog('stdio')
        yield stdio_log.finish()

        command_result = cmd.results()
        if command_result in (FAILURE, CANCELLED):
            return command_result

        property_changes = {}

        if self.property:
            result = self.observer.getStdout()
            if self.strip:
                result = result.strip()
            propname = self.property
            self.setProperty(propname, result, "SetPropertyFromCommand Step")
            property_changes[propname] = result
        else:
            new_props = self.extract_fn(
                cmd.rc, self.observer.getStdout(), self.observer.getStderr()
            )
            for k, v in new_props.items():
                self.setProperty(k, v, "SetPropertyFromCommand Step")
            property_changes = new_props

        props_set = [f"{k}: {v!r}" for k, v in sorted(property_changes.items())]
        yield self.addCompleteLog('property changes', "\n".join(props_set))

        if len(property_changes) > 1:
            self.descriptionDone = f'{len(property_changes)} properties set'
        elif len(property_changes) == 1:
            self.descriptionDone = f'property \'{next(iter(property_changes))}\' set'
        return command_result


class ShellCommand(buildstep.ShellMixin, buildstep.BuildStep):
    name = 'shell'

    def __init__(self, **kwargs: Any) -> None:
        if self.is_exact_step_class(ShellCommand):
            if 'command' not in kwargs:
                config.error("ShellCommand's `command' argument is not specified")

            # check validity of arguments being passed to RemoteShellCommand
            valid_rsc_args = [
                "command",
                "env",
                "want_stdout",
                "want_stderr",
                "timeout",
                "maxTime",
                "max_lines",
                "sigtermTime",
                "logfiles",
                "lazylogfiles",
                "usePTY",
                "logEnviron",
                "collectStdout",
                "collectStderr",
                "interruptSignal",
                "initialStdin",
                "decodeRC",
                "stdioLogName",
                "workdir",
                *buildstep.BuildStep._params_names,
            ]

            invalid_args = []
            for arg in kwargs:
                if arg not in valid_rsc_args:
                    invalid_args.append(arg)

            if invalid_args:
                config.error(
                    "Invalid argument(s) passed to ShellCommand: " + ', '.join(invalid_args)
                )

        kwargs = self.setupShellMixin(kwargs)
        super().__init__(**kwargs)

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        cmd = yield self.makeRemoteShellCommand()
        yield self.runCommand(cmd)
        return cmd.results()


class Configure(ShellCommand):
    name = "configure"
    haltOnFailure = True
    flunkOnFailure = True
    description = "configuring"
    descriptionDone = "configure"
    command = ["./configure"]


class WarningCountingShellCommand(buildstep.ShellMixin, CompositeStepMixin, buildstep.BuildStep):
    renderables = [
        'suppressionFile',
        'suppressionList',
        'warningPattern',
        'directoryEnterPattern',
        'directoryLeavePattern',
        'maxWarnCount',
    ]

    warnCount = 0
    warningPattern: str | re.Pattern[str] = '(?i).*warning[: ].*'
    # The defaults work for GNU Make.
    directoryEnterPattern: str | re.Pattern[str] = (
        "make.*: Entering directory [\u2019\"`'](.*)[\u2019'`\"]"
    )
    directoryLeavePattern: str | re.Pattern[str] = "make.*: Leaving directory"
    suppressionFile: str | None = None

    suppressionRangeRe = re.compile(r":\s*(?P<start>[0-9]+)(?:-(?P<end>[0-9]+))?\s*$")

    class Sentinel:
        pass

    _sentinel = Sentinel()

    def __init__(
        self,
        warningPattern: str | re.Pattern[str] | Sentinel = _sentinel,
        warningExtractor: Any = None,
        maxWarnCount: int | None = None,
        directoryEnterPattern: str | None = None,
        directoryLeavePattern: str | None = None,
        suppressionFile: str | None = None,
        suppressionList: Sequence[Sequence[Any]]
        | IMaybeRenderableType[Sequence[Sequence[Any]]]
        | None = None,
        **kwargs: Any,
    ) -> None:
        # See if we've been given a regular expression to use to match
        # warnings. If not, use a default that assumes any line with "warning"
        # present is a warning. This may lead to false positives in some cases.
        if not isinstance(warningPattern, self.Sentinel):
            self.warningPattern = warningPattern
        if directoryEnterPattern:
            self.directoryEnterPattern = directoryEnterPattern
        if directoryLeavePattern:
            self.directoryLeavePattern = directoryLeavePattern
        if suppressionFile:
            self.suppressionFile = suppressionFile
        # self.suppressions is already taken, so use something else
        self.suppressionList = suppressionList
        if warningExtractor:
            self.warningExtractor = warningExtractor
        else:
            self.warningExtractor = WarningCountingShellCommand.warnExtractWholeLine
        self.maxWarnCount = maxWarnCount

        if self.is_exact_step_class(WarningCountingShellCommand) and not kwargs.get('command'):
            # WarningCountingShellCommand class is directly instantiated.
            # Explicitly check that command is set to prevent runtime error
            # later.
            config.error("WarningCountingShellCommand's 'command' argument is not specified")

        kwargs = self.setupShellMixin(kwargs)
        super().__init__(**kwargs)

        self.suppressions: list[Any] = []
        self.directoryStack: list[str] = []

        self.warnCount = 0
        self.loggedWarnings: list[str] = []

        if self.warningPattern is not None:
            self.addLogObserver(
                'stdio', logobserver.LineConsumerLogObserver(self.warningLogConsumer)
            )

    def addSuppression(self, suppressionList: Sequence[Sequence[Any]]) -> None:
        """
        This method can be used to add patters of warnings that should
        not be counted.

        It takes a single argument, a list of patterns.

        Each pattern is a 4-tuple (FILE-RE, WARN-RE, START, END).

        FILE-RE is a regular expression (string or compiled regexp), or None.
        If None, the pattern matches all files, else only files matching the
        regexp. If directoryEnterPattern is specified in the class constructor,
        matching is against the full path name, eg. src/main.c.

        WARN-RE is similarly a regular expression matched against the
        text of the warning, or None to match all warnings.

        START and END form an inclusive line number range to match against. If
        START is None, there is no lower bound, similarly if END is none there
        is no upper bound."""

        for fileRe, warnRe, start, end in suppressionList:
            if fileRe is not None and isinstance(fileRe, str):
                fileRe = re.compile(fileRe)
            if warnRe is not None and isinstance(warnRe, str):
                warnRe = re.compile(warnRe)
            self.suppressions.append((fileRe, warnRe, start, end))

    def warnExtractWholeLine(
        self, line: str, match: re.Match[str] | None
    ) -> tuple[None, None, str]:
        """
        Extract warning text as the whole line.
        No file names or line numbers."""
        return (None, None, line)

    def warnExtractFromRegexpGroups(
        self, line: str, match: re.Match[str] | None
    ) -> tuple[str | None, int | None, str | None]:
        """
        Extract file name, line number, and warning text as groups (1,2,3)
        of warningPattern match."""
        assert match is not None
        file = match.group(1)
        lineNo = match.group(2)
        if lineNo is not None:
            lineNo = int(lineNo)
        text = match.group(3)
        return (file, lineNo, text)

    def warningLogConsumer(self) -> Any:
        # Now compile a regular expression from whichever warning pattern we're
        # using
        wre_raw = self.warningPattern
        wre: re.Pattern[str] = re.compile(wre_raw) if isinstance(wre_raw, str) else wre_raw

        directoryEnterRe_raw = self.directoryEnterPattern
        directoryEnterRe: re.Pattern[str] | None = (
            re.compile(directoryEnterRe_raw)
            if isinstance(directoryEnterRe_raw, str)
            else directoryEnterRe_raw
        )

        directoryLeaveRe_raw = self.directoryLeavePattern
        directoryLeaveRe: re.Pattern[str] | None = (
            re.compile(directoryLeaveRe_raw)
            if isinstance(directoryLeaveRe_raw, str)
            else directoryLeaveRe_raw
        )

        # Check if each line in the output from this command matched our
        # warnings regular expressions. If did, bump the warnings count and
        # add the line to the collection of lines with warnings
        self.loggedWarnings = []
        while True:
            _, line = yield
            if directoryEnterRe:
                match = directoryEnterRe.search(line)
                if match:
                    self.directoryStack.append(match.group(1))
                    continue
            if directoryLeaveRe and self.directoryStack and directoryLeaveRe.search(line):
                self.directoryStack.pop()
                continue

            match = wre.match(line)
            if match:
                self.maybeAddWarning(self.loggedWarnings, line, match)

    def maybeAddWarning(self, warnings: list[str], line: str, match: re.Match[str]) -> None:
        if self.suppressions:
            (file, lineNo, text) = self.warningExtractor(self, line, match)
            lineNo = lineNo and int(lineNo)

            if file is not None and file != "" and self.directoryStack:
                currentDirectory = '/'.join(self.directoryStack)
                if currentDirectory is not None and currentDirectory != "":
                    file = f"{currentDirectory}/{file}"

            # Skip adding the warning if any suppression matches.
            for fileRe, warnRe, start, end in self.suppressions:
                if not (file is None or fileRe is None or fileRe.match(file)):
                    continue
                if not (warnRe is None or warnRe.search(text)):
                    continue
                if start is not None and (lineNo is None or lineNo < start):
                    continue
                if end is not None and (lineNo is None or lineNo > end):
                    continue
                return

        warnings.append(line)
        self.warnCount += 1

    @defer.inlineCallbacks
    def setup_suppression(self) -> InlineCallbacksType[None]:
        if self.suppressionList is not None:
            self.addSuppression(self.suppressionList)  # type: ignore[arg-type]

        if self.suppressionFile is not None:
            # Create a temporary file to avoid reading everything into memory at once.
            fd, tmpname = tempfile.mkstemp(prefix='buildbot-suppressions-')
            os.close(fd)
            # Use uploadFile directly with FileWriter to download to a temp file.
            # This avoids loading the entire file into the master's memory.
            writer = remotetransfer.FileWriter(tmpname, maxsize=None, mode=None)
            try:
                upload_args = {
                    'workdir': self.workdir,
                    'writer': writer,
                    'maxsize': None,
                    'blocksize': 32 * 1024,
                }
                if self.workerVersionIsOlderThan('uploadFile', '3.0'):
                    upload_args['slavesrc'] = self.suppressionFile
                else:
                    upload_args['workersrc'] = self.suppressionFile

                yield self.runRemoteCommand(
                    'uploadFile',
                    upload_args,
                    abandonOnFailure=True,
                )

                # Parse the file in a background thread to prevent blocking the master's main event
                # loop.
                suppressions = yield threads.deferToThread(self._parse_suppression_file, tmpname)
                self.addSuppression(suppressions)
            finally:
                writer.cancel()
                if os.path.exists(tmpname):
                    os.unlink(tmpname)

    def _parse_suppression_file(self, filename: str) -> list[Any]:
        suppressions = []
        with open(filename, encoding='utf-8', errors='replace') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                file, _, test = line.partition(':')
                file = file.strip()
                start = end = None
                match = self.suppressionRangeRe.search(test)
                if match:
                    test = test[: match.start()]
                    start = int(match.group('start'))
                    end = int(match.group('end') or start)
                test = test.strip()
                if file and test and not test.startswith(':'):
                    suppressions.append((file, test, start, end))
        return suppressions

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        yield self.setup_suppression()

        cmd = yield self.makeRemoteShellCommand()
        yield self.runCommand(cmd)

        yield self.finish_logs()
        yield self.createSummary()
        return self.evaluateCommand(cmd)

    @defer.inlineCallbacks
    def finish_logs(self) -> InlineCallbacksType[None]:
        stdio_log = yield self.getLog('stdio')
        yield stdio_log.finish()

    @defer.inlineCallbacks
    def createSummary(self) -> InlineCallbacksType[None]:
        """
        Match log lines against warningPattern.

        Warnings are collected into another log for this step, and the
        build-wide 'warnings-count' is updated."""

        # If there were any warnings, make the log if lines with warnings
        # available
        if self.warnCount:
            yield self.addCompleteLog(
                f"warnings ({self.warnCount})", "\n".join(self.loggedWarnings) + "\n"
            )

        warnings_stat = self.getStatistic('warnings', 0)
        self.setStatistic('warnings', warnings_stat + self.warnCount)

        old_count = self.getProperty("warnings-count", 0)
        self.setProperty(
            "warnings-count", old_count + self.warnCount, "WarningCountingShellCommand"
        )

    def evaluateCommand(self, cmd: Any) -> int:
        result = cmd.results()
        if self.maxWarnCount is not None and self.warnCount > self.maxWarnCount:
            result = worst_status(result, FAILURE)
        elif self.warnCount:
            result = worst_status(result, WARNINGS)
        return result


class Compile(WarningCountingShellCommand):
    name = "compile"
    haltOnFailure = True
    flunkOnFailure = True
    description = ["compiling"]
    descriptionDone = ["compile"]
    command = ["make", "all"]


class Test(WarningCountingShellCommand):
    name = "test"
    warnOnFailure = True
    description = ["testing"]
    descriptionDone = ["test"]
    command = ["make", "test"]

    def setTestResults(
        self, total: int = 0, failed: int = 0, passed: int = 0, warnings: int = 0
    ) -> None:
        """
        Called by subclasses to set the relevant statistics; this actually
        adds to any statistics already present
        """
        total += self.getStatistic('tests-total', 0)
        self.setStatistic('tests-total', total)
        failed += self.getStatistic('tests-failed', 0)
        self.setStatistic('tests-failed', failed)
        warnings += self.getStatistic('tests-warnings', 0)
        self.setStatistic('tests-warnings', warnings)
        passed += self.getStatistic('tests-passed', 0)
        self.setStatistic('tests-passed', passed)

    def getResultSummary(self) -> dict[str, str]:
        description: list[str | bytes] = []

        if self.hasStatistic('tests-total'):
            total = self.getStatistic("tests-total", 0)
            failed = self.getStatistic("tests-failed", 0)
            passed = self.getStatistic("tests-passed", 0)
            warnings = self.getStatistic("tests-warnings", 0)
            if not total:
                total = failed + passed + warnings

            if total:
                description += [str(total), 'tests']
            if passed:
                description += [str(passed), 'passed']
            if warnings:
                description += [str(warnings), 'warnings']
            if failed:
                description += [str(failed), 'failed']

            if description:
                summary = join_list(description)
                if self.results != SUCCESS:
                    summary += f' ({statusToString(self.results)})'
                    if self.timed_out:
                        summary += " (timed out)"
                return {'step': summary}

        return super().getResultSummary()


class PerlModuleTestObserver(logobserver.LogLineObserver):
    warningPattern: re.Pattern[str] | None

    def __init__(self, warningPattern: str | re.Pattern[str] | None) -> None:
        super().__init__()
        if warningPattern:
            self.warningPattern = re.compile(warningPattern)
        else:
            self.warningPattern = None
        self.rc = SUCCESS
        self.total = 0
        self.failed = 0
        self.warnings = 0
        self.newStyle = False
        self.complete = False

    failedRe = re.compile(r"Tests: \d+ Failed: (\d+)\)")
    testsRe = re.compile(r"Files=\d+, Tests=(\d+)")
    oldFailureCountsRe = re.compile(r"(\d+)/(\d+) subtests failed")
    oldSuccessCountsRe = re.compile(r"Files=\d+, Tests=(\d+),")

    def outLineReceived(self, line: str) -> None:
        if self.warningPattern is not None and self.warningPattern.match(line):
            self.warnings += 1
        if self.newStyle:
            if line.startswith('Result: FAIL'):
                self.rc = FAILURE
            mo = self.failedRe.search(line)
            if mo:
                self.failed += int(mo.group(1))
                if self.failed:
                    self.rc = FAILURE
            mo = self.testsRe.search(line)
            if mo:
                self.total = int(mo.group(1))
        else:
            if line.startswith('Test Summary Report'):
                self.newStyle = True
            mo = self.oldFailureCountsRe.search(line)
            if mo:
                self.failed = int(mo.group(1))
                self.total = int(mo.group(2))
                self.rc = FAILURE
            mo = self.oldSuccessCountsRe.search(line)
            if mo:
                self.total = int(mo.group(1))


class PerlModuleTest(Test):
    command = ["prove", "--lib", "lib", "-r", "t"]
    total = 0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.observer = PerlModuleTestObserver(warningPattern=self.warningPattern)
        self.addLogObserver('stdio', self.observer)

    def evaluateCommand(self, cmd: Any) -> int:
        if self.observer.total:
            passed = self.observer.total - self.observer.failed

            self.setTestResults(
                total=self.observer.total,
                failed=self.observer.failed,
                passed=passed,
                warnings=self.observer.warnings,
            )

        rc = self.observer.rc
        if rc == SUCCESS and self.observer.warnings:
            rc = WARNINGS
        # the command can fail without reporting any failed test, e.g. when it cannot be started
        return worst_status(rc, cmd.results())
