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

from typing import Any
from unittest import mock

from buildbot.test.steps import TestBuildStepMixin
from buildbot.util.twisted import async_to_deferred


class SourceStepMixin(TestBuildStepMixin):
    """
    Support for testing source steps.  Aside from the capabilities of
    L{TestBuildStepMixin}, this adds:

     - fake sourcestamps

    The following instance variables are available after C{setup_step}, in
    addition to those made available by L{TestBuildStepMixin}:

    @ivar sourcestamp: fake SourceStamp for the build
    """

    def setup_step(  # type: ignore[override]
        self, step: Any, args: dict[str, Any] | None = None, patch: Any = None, **kwargs: Any
    ) -> Any:
        """
        Set up C{step} for testing.  This calls L{TestBuildStepMixin}'s C{setup_step}
        and then does setup specific to a Source step.
        """
        step = super().setup_step(step, **kwargs)

        if args is None:
            args = {}

        ss = self.sourcestamp = mock.Mock(name="sourcestamp")
        ss.ssid = 9123
        ss.branch = args.get('branch', None)
        ss.revision = args.get('revision', None)
        ss.project = ''
        ss.repository = ''
        ss.patch = patch
        ss.patch_info = None
        ss.changes = []
        self.build.getSourceStamp = lambda x=None: ss  # type: ignore[method-assign,misc]
        return step

    @async_to_deferred
    async def run_retried_step(self, repeats: int) -> None:
        """
        Run a step set up with C{retry=(0, repeats)} whose first checkout fails, and check that
        its log announces the retry.
        """
        await self.run_step()
        self.assertIn(
            f'Checkout failed, trying {repeats} more times after 0 seconds\n',
            self.get_nth_step(0).logs['stdio'].header,  # type: ignore[attr-defined]
        )
