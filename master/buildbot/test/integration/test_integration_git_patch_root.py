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
from pathlib import Path
from typing import Any

from twisted.trial.unittest import SkipTest

from buildbot.config import BuilderConfig
from buildbot.plugins import schedulers
from buildbot.plugins import steps
from buildbot.plugins import util
from buildbot.process.factory import BuildFactory
from buildbot.process.results import SUCCESS
from buildbot.test.util.decorators import skipUnlessPlatformIs
from buildbot.test.util.git_repository import TestGitRepository
from buildbot.test.util.integration import RunMasterBase

PATCH = b"""\
--- a/f.txt
+++ b/f.txt
@@ -1 +1 @@
-original
+patched
"""


class GitPatchRoot(RunMasterBase):
    """Runs a build with a patch, then one without, in the same workdir"""

    def create_repository(self, path: Path, subdir: str) -> TestGitRepository:
        try:
            repo = TestGitRepository(path)
        except FileNotFoundError as e:
            raise SkipTest("Can't find git binary") from e
        (path / subdir).mkdir(exist_ok=True)
        repo.create_file_text(f'{subdir}/f.txt', 'original\n')
        repo.create_file_text('.gitignore', '*.o\n')
        repo.exec_git(['add', '.'])
        repo.commit('initial')
        return repo

    async def setup_config(
        self, repo: TestGitRepository, root: str, submodules: bool = False
    ) -> None:
        f = BuildFactory()
        f.addStep(
            steps.Git(
                repourl=str(repo.repository_path),
                branch='main',
                mode='incremental',
                codebase='foo',
                submodules=submodules,
                # the submodule is cloned from a local path
                config={'protocol.file.allow': 'always'},
            )
        )
        f.addStep(
            steps.ShellCommand(
                command=['sh', '-c', 'echo $(ls) $(cat f.txt); touch out.o'],
                workdir=f'build/{root}',
            )
        )
        await self.setup_master({
            'schedulers': [
                schedulers.ForceScheduler(
                    name='force',
                    codebases=[util.CodebaseParameter('foo', patch=util.PatchParameter())],
                    builderNames=['testy'],
                )
            ],
            'builders': [BuilderConfig(name='testy', workernames=['local1'], factory=f)],
        })

    async def assert_build_sees(self, expected: str, force_params: dict[str, Any]) -> None:
        build = await self.doForceBuild(wantSteps=True, wantLogs=True, forceParams=force_params)
        self.assertEqual(build['results'], SUCCESS)
        log = build['steps'][-1]['logs'][0]['contents']['content']
        self.assertEqual([line[1:] for line in log.splitlines() if line[0] == 'o'], [expected])

    @skipUnlessPlatformIs('posix')
    async def test_subdir(self) -> None:
        repo = self.create_repository(Path(os.path.abspath(self.mktemp())), 'sub')
        await self.setup_config(repo, 'sub')
        await self.assert_build_sees(
            'f.txt patched', {'foo_patch_body': PATCH, 'foo_patch_subdir': 'sub'}
        )
        await self.assert_build_sees('f.txt original', {})

    @skipUnlessPlatformIs('posix')
    async def test_submodule(self) -> None:
        top = Path(os.path.abspath(self.mktemp()))
        lib = self.create_repository(top / 'lib', '.')
        repo = self.create_repository(top / 'repo', 'sub')
        repo.exec_git([
            '-c',
            'protocol.file.allow=always',
            'submodule',
            'add',
            str(lib.repository_path),
            'mod',
        ])
        repo.commit('add submodule')
        await self.setup_config(repo, 'mod', submodules=True)
        await self.assert_build_sees(
            'f.txt patched', {'foo_patch_body': PATCH, 'foo_patch_subdir': 'mod'}
        )
        await self.assert_build_sees('f.txt original', {})
