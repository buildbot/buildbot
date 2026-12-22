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

import stat
from typing import TYPE_CHECKING
from typing import Any

from twisted.internet import defer

from buildbot.process.buildstep import FAILURE
from buildbot.process.buildstep import SUCCESS
from buildbot.process.buildstep import BuildStep
from buildbot.process.results import worst_status
from buildbot.steps.worker import CompositeStepMixin

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class DownloadSecretsToWorker(BuildStep, CompositeStepMixin):
    name = 'download_secrets_to_worker'

    renderables = ['secret_to_be_populated']

    def __init__(self, populated_secret_list: Any, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.secret_to_be_populated = populated_secret_list

    @defer.inlineCallbacks
    def runPopulateSecrets(self) -> InlineCallbacksType[int]:
        result = SUCCESS
        for path, secretvalue in self.secret_to_be_populated:
            if not isinstance(path, str):
                raise ValueError(f"Secret path {path} is not a string")
            self.secret_to_be_interpolated = secretvalue
            res = yield self.downloadFileContentToWorker(
                path, self.secret_to_be_interpolated, mode=stat.S_IRUSR | stat.S_IWUSR
            )
            result = worst_status(result, res)
        return result

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        res = yield self.runPopulateSecrets()
        return res


class RemoveWorkerFileSecret(BuildStep, CompositeStepMixin):
    name = 'remove_worker_file_secret'

    renderables = ['secret_to_be_populated']

    def __init__(self, populated_secret_list: Any, logEnviron: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.logEnviron = logEnviron
        self.secret_to_be_populated = populated_secret_list

    @defer.inlineCallbacks
    def runRemoveWorkerFileSecret(self) -> InlineCallbacksType[int]:
        assert self.build is not None
        all_results = []
        for path, _ in self.secret_to_be_populated:
            # DownloadSecretsToWorker writes relative paths under the workdir, but rmfile does not
            # use the workdir. The worker expands a leading "~" in the path, but not in the workdir.
            if not path.startswith('~'):
                path = self.build.path_module.join('.', self.workdir, path)
            res = yield self.runRmFile(path, abandonOnFailure=False)
            all_results.append(res)
        if FAILURE in all_results:
            result = FAILURE
        else:
            result = SUCCESS
        return result

    @defer.inlineCallbacks
    def run(self) -> InlineCallbacksType[int]:
        res = yield self.runRemoveWorkerFileSecret()
        return res
