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
# Portions Copyright Buildbot Team Members
from __future__ import annotations

import os
from typing import TYPE_CHECKING
from typing import Any

from packaging.version import Version
from twisted.internet import defer

import buildbot
from buildbot.config import error
from buildbot.worker.base import Worker

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class LocalWorker(Worker):
    LocalWorkerFactory: Any = None
    remote_worker: Any = None

    def checkConfig(self, name: str, workdir: str | None = None, **kwargs: Any) -> None:  # type: ignore[override]
        kwargs['password'] = None
        super().checkConfig(name, **kwargs)
        self.LocalWorkerFactory = None
        try:
            # importing here to avoid dependency on buildbot worker package
            from buildbot_worker.bot import LocalWorker as RemoteLocalWorker  # noqa: PLC0415

            self.LocalWorkerFactory = RemoteLocalWorker
        except ImportError:
            error(
                "LocalWorker needs the buildbot-worker package installed "
                "(pip install buildbot-worker)"
            )
        else:
            self._check_worker_version()
        self.remote_worker = None

    def _check_worker_version(self) -> None:
        import buildbot_worker  # noqa: PLC0415

        master_version = Version(buildbot.version)
        worker_version = Version(buildbot_worker.version)
        if master_version.base_version != worker_version.base_version:
            error(
                f"LocalWorker needs buildbot-worker {master_version.base_version} to match the master "
                f"{buildbot.version}, but buildbot-worker {buildbot_worker.version} is installed "
                f"(pip install 'buildbot-worker~={master_version.base_version}')"
            )

    @defer.inlineCallbacks
    def reconfigService(  # type: ignore[override]
        self, name: str, workdir: str | None = None, **kwargs: Any
    ) -> InlineCallbacksType[None]:
        kwargs['password'] = None
        yield super().reconfigService(name, **kwargs)
        if workdir is None:
            workdir = name
        workdir = os.path.abspath(os.path.join(self.master.basedir, "workers", workdir))
        if not os.path.isdir(workdir):
            os.makedirs(workdir)

        if self.remote_worker is None:
            # create the actual worker as a child service
            # we only create at reconfig, to avoid polluting memory in case of
            # reconfig
            self.remote_worker = self.LocalWorkerFactory(name, workdir)
            yield self.remote_worker.setServiceParent(self)
        else:
            # The case of a reconfig, we forward the parameters
            self.remote_worker.bot.basedir = workdir
