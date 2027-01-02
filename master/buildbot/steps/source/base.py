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
from typing import cast

from twisted.internet import defer
from twisted.internet import task
from twisted.python import log

from buildbot.process import buildstep
from buildbot.process import properties
from buildbot.process import remotecommand
from buildbot.process.results import FAILURE
from buildbot.steps.worker import CompositeStepMixin
from buildbot.util import bytes2unicode

if TYPE_CHECKING:
    from collections.abc import Awaitable
    from collections.abc import Callable

    from twisted.python.failure import Failure

    from buildbot.process.buildrequest import TempChange
    from buildbot.process.buildrequest import TempSourceStamp
    from buildbot.process.log import Log
    from buildbot.util.twisted import InlineCallbacksType


class Source(buildstep.BuildStep, CompositeStepMixin):
    """This is a base class to generate a source tree in the worker.
    Each version control system has a specialized subclass, and is expected
    to override __init__ and implement computeSourceRevision() and
    run_vc(). The class as a whole builds up the self.args dictionary, then
    starts a RemoteCommand with those arguments.
    """

    renderables = ['description', 'descriptionDone', 'descriptionSuffix', 'workdir', 'env']

    description = None  # set this to a list of short strings to override
    descriptionDone = None  # alternate description when the step is complete
    descriptionSuffix = None  # extra information to append to suffix

    # if the checkout fails, there's no point in doing anything else
    haltOnFailure = True
    flunkOnFailure = True

    branch: str | None = None  # the default branch, should be set in __init__
    stdio_log: Log
    sourcestamp: TempSourceStamp | None

    def __init__(
        self,
        workdir: str | None = None,
        mode: str = 'update',
        alwaysUseLatest: bool = False,
        timeout: int = 20 * 60,
        retry: tuple[int, int] | None = None,
        env: dict[str, Any] | None = None,
        logEnviron: bool = True,
        description: str | list[str] | None = None,
        descriptionDone: str | list[str] | None = None,
        descriptionSuffix: str | list[str] | None = None,
        codebase: str = '',
        **kwargs: Any,
    ) -> None:
        """
        @type  workdir: string
        @param workdir: local directory (relative to the Builder's root)
                        where the tree should be placed

        @type  alwaysUseLatest: boolean
        @param alwaysUseLatest: whether to always update to the most
        recent available sources for this build.

        Normally the Source step asks its Build for a list of all
        Changes that are supposed to go into the build, then computes a
        'source stamp' (revision number or timestamp) that will cause
        exactly that set of changes to be present in the checked out
        tree. This is turned into, e.g., 'cvs update -D timestamp', or
        'svn update -r revnum'. If alwaysUseLatest=True, bypass this
        computation and always update to the latest available sources
        for each build.

        The source stamp helps avoid a race condition in which someone
        commits a change after the master has decided to start a build
        but before the worker finishes checking out the sources. At best
        this results in a build which contains more changes than the
        buildmaster thinks it has (possibly resulting in the wrong
        person taking the blame for any problems that result), at worst
        is can result in an incoherent set of sources (splitting a
        non-atomic commit) which may not build at all.

        @type logEnviron: boolean
        @param logEnviron: If this option is true (the default), then the
                           step's logfile will describe the environment
                           variables on the worker. In situations where the
                           environment is not relevant and is long, it may
                           be easier to set logEnviron=False.

        @type codebase: string
        @param codebase: Specifies which changes in a build are processed by
        the step. The default codebase value is ''. The codebase must correspond
        to a codebase assigned by the codebaseGenerator. If no codebaseGenerator
        is defined in the master then codebase doesn't need to be set, the
        default value will then match all changes.
        """

        descriptions_for_mode = {"clobber": "checkout", "export": "exporting"}
        descriptionDones_for_mode = {"clobber": "checkout", "export": "export"}

        if not description:
            description = [descriptions_for_mode.get(mode, "updating")]
        if not descriptionDone:
            descriptionDone = [descriptionDones_for_mode.get(mode, "update")]
        if not descriptionSuffix and codebase:
            descriptionSuffix = [codebase]

        super().__init__(
            description=description,
            descriptionDone=descriptionDone,
            descriptionSuffix=descriptionSuffix,
            **kwargs,
        )

        # This will get added to args later, after properties are rendered
        self.workdir: str = workdir  # type: ignore[assignment]

        self.sourcestamp = None

        self.codebase = codebase
        if self.codebase:
            self.name = properties.Interpolate(
                "%(kw:name)s-%(kw:codebase)s", name=self.name, codebase=self.codebase
            )

        self.alwaysUseLatest = alwaysUseLatest

        self.logEnviron = logEnviron
        self.env = env
        self.timeout = timeout
        self.retry = retry
        self._retry_wait: defer.Deferred[None] | None = None

    def _hasAttrGroupMember(self, attrGroup: str, attr: str) -> bool:
        """
        The hasattr equivalent for attribute groups: returns whether the given
        member is in the attribute group.
        """
        method_name = f'{attrGroup}_{attr}'
        return hasattr(self, method_name)

    def _getAttrGroupMember(self, attrGroup: str, attr: str) -> Any:
        """
        The getattr equivalent for attribute groups: gets and returns the
        attribute group member.
        """
        method_name = f'{attrGroup}_{attr}'
        return getattr(self, method_name)

    def _listAttrGroupMembers(self, attrGroup: str) -> list[str]:
        """
        Returns a list of all members in the attribute group.
        """
        from inspect import getmembers  # noqa: PLC0415
        from inspect import ismethod  # noqa: PLC0415

        methods = getmembers(self, ismethod)
        group_prefix = attrGroup + '_'
        group_len = len(group_prefix)
        group_members = [
            method[0][group_len:] for method in methods if method[0].startswith(group_prefix)
        ]
        return group_members

    def updateSourceProperty(self, name: str, value: Any, source: str = '') -> None:
        """
        Update a property, indexing the property by codebase if codebase is not
        ''.  Source steps should generally use this instead of setProperty.
        """
        # pick a decent source name
        if source == '':
            source = self.__class__.__name__

        if self.codebase != '':
            assert not isinstance(self.getProperty(name, None), str), (
                f"Sourcestep {self.name} has a codebase, other sourcesteps don't"
            )
            property_dict = self.getProperty(name, {})
            property_dict[self.codebase] = value
            super().setProperty(name, property_dict, source)
        else:
            assert not isinstance(self.getProperty(name, None), dict), (
                f"Sourcestep {self.name} does not have a codebase, other sourcesteps do"
            )
            super().setProperty(name, value, source)

    def computeSourceRevision(self, changes: list[TempChange] | None) -> Any:
        """Each subclass must implement this method to do something more
        precise than -rHEAD every time. For version control systems that use
        repository-wide change numbers (SVN, P4), this can simply take the
        maximum such number from all the changes involved in this build. For
        systems that do not (CVS), it needs to create a timestamp based upon
        the latest Change, the Build's treeStableTimer, and an optional
        self.checkoutDelay value."""
        return None

    @defer.inlineCallbacks
    def applyPatch(self, patch: Any) -> InlineCallbacksType[int]:
        patch_command = [
            'patch',
            f'-p{patch[0]}',
            '--remove-empty-files',
            '--force',
            '--forward',
            '-i',
            '.buildbot-diff',
        ]
        cmd = remotecommand.RemoteShellCommand(
            self.workdir, patch_command, env=self.env, logEnviron=self.logEnviron
        )

        cmd.useLog(self.stdio_log, False)
        yield self.runCommand(cmd)
        if cmd.didFail():
            raise buildstep.BuildStepFailed()
        return cast(int, cmd.rc)

    @defer.inlineCallbacks
    def patch(self, patch: Any) -> InlineCallbacksType[int]:
        assert self.build is not None
        diff = patch[1]
        root = None
        if len(patch) >= 3:
            root = patch[2]

        # sourcedirIsPatched looks for the marker at the source root, not the patch root
        source_root = self.workdir
        if root:
            assert self.build.path_cls is not None
            # only the worker can resolve "..", as the directory before it may be a symlink
            root_path = self.build.path_cls(root)
            if not root_path.anchor and '..' not in root_path.parts:
                self.workdir = str(self.build.path_cls(self.workdir) / root_path)

        yield self.downloadFileContentToWorker('.buildbot-diff', diff)
        yield self.downloadFileContentToWorker(
            '.buildbot-patched', 'patched\n', workdir=source_root
        )
        yield self.applyPatch(patch)
        cmd = remotecommand.RemoteCommand(
            'rmdir',
            {
                'dir': self.build.path_module.join(self.workdir, ".buildbot-diff"),
                'logEnviron': self.logEnviron,
            },
        )
        cmd.useLog(self.stdio_log, False)
        yield self.runCommand(cmd)

        if cmd.didFail():
            raise buildstep.BuildStepFailed()
        return cast(int, cmd.rc)

    def interrupt(self, reason: str | Failure) -> defer.Deferred[None]:
        d = super().interrupt(reason)
        if self._retry_wait is not None:
            self._retry_wait.cancel()
        return d

    async def _retry_checkout(
        self,
        checkout: Callable[[], Awaitable[Any]],
        clobber: Callable[[], Awaitable[Any]] | None = None,
    ) -> None:
        """Run ``checkout`` until it returns 0, according to ``retry``.

        ``clobber`` runs before each new attempt. Fails the step if no attempt succeeds.
        """
        assert self.master is not None
        delay, repeats = self.retry or (0, 0)
        for attempt in range(max(repeats, 0) + 1):
            if attempt:
                # started before the announcement, so that interrupt() can already cancel it
                self._retry_wait = task.deferLater(self.master.reactor, delay)
                await self.stdio_log.addHeader(  # type: ignore[attr-defined]
                    f"Checkout failed, trying {repeats - attempt + 1} more times "
                    f"after {delay} seconds\n"
                )
                try:
                    await self._retry_wait
                except defer.CancelledError:
                    break
                finally:
                    self._retry_wait = None
                if clobber is not None:
                    await clobber()
            rc = await checkout()
            if rc == 0:
                return
            if self.stopped:
                break
        raise buildstep.BuildStepFailed()

    def sourcedirIsPatched(self) -> defer.Deferred[bool]:
        assert self.build is not None
        d = self.pathExists(self.build.path_module.join(self.workdir, '.buildbot-patched'))
        return d

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        if getattr(self, 'startVC', None) is not None:
            msg = (
                'Old-style source steps are no longer supported. Please convert your custom '
                'source step to new style (replace startVC with run_vc and convert all used '
                'old style APIs to new style). Please consider contributing the source step to '
                'upstream BuildBot so that such migrations can be avoided in the future.'
            )
            raise NotImplementedError(msg)

        if not self.alwaysUseLatest:
            # what source stamp would this step like to use?
            assert self.build is not None
            s = self.build.getSourceStamp(self.codebase)
            self.sourcestamp = s

            if s:
                # if branch is None, then use the Step's "default" branch
                branch = s.branch or self.branch
                # if revision is None, use the latest sources (-rHEAD)
                revision = s.revision
                if not revision:
                    revision = self.computeSourceRevision(s.changes)
                    # the revision property is currently None, so set it to something
                    # more interesting
                    if revision is not None:
                        self.updateSourceProperty('revision', str(revision))

                # if patch is None, then do not patch the tree after checkout

                # 'patch' is None or a tuple of (patchlevel, diff, root)
                # root is optional.
                patch = s.patch
                if patch:
                    yield self.addCompleteLog("patch", bytes2unicode(patch[1], errors='ignore'))
            else:
                log.msg(f"No sourcestamp found in build for codebase '{self.codebase}'")
                self.descriptionDone = f"Codebase {self.codebase} not in build"
                yield self.addCompleteLog(
                    "log", f"No sourcestamp found in build for codebase '{self.codebase}'"
                )
                return FAILURE

        else:
            revision = None
            branch = self.branch
            patch = None

        res = yield self.run_vc(branch, revision, patch)  # type: ignore[attr-defined]
        return res
