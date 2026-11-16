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

from parameterized import parameterized
from twisted.internet import defer
from twisted.internet import error
from twisted.logger import LogLevel
from twisted.logger import capturedLogs
from twisted.trial import unittest

from buildbot import config as bbconfig
from buildbot.interfaces import WorkerSetupError
from buildbot.process import remotetransfer
from buildbot.process.properties import Interpolate
from buildbot.process.results import EXCEPTION
from buildbot.process.results import FAILURE
from buildbot.process.results import RETRY
from buildbot.process.results import SUCCESS
from buildbot.steps.source import git
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.steps import ExpectCpdir
from buildbot.test.steps import ExpectDownloadFile
from buildbot.test.steps import ExpectListdir
from buildbot.test.steps import ExpectMkdir
from buildbot.test.steps import ExpectRemoteRef
from buildbot.test.steps import ExpectRmdir
from buildbot.test.steps import ExpectShell
from buildbot.test.steps import ExpectStat
from buildbot.test.steps import TestBuildStepMixin
from buildbot.test.util import config
from buildbot.test.util import sourcesteps
from buildbot.util import unicode2bytes
from buildbot.util.git_credential import GitCredentialOptions
from buildbot.util.twisted import async_to_deferred


class TestGit(
    sourcesteps.SourceStepMixin, config.ConfigErrorsMixin, TestReactorMixin, unittest.TestCase
):
    stepClass = git.Git
    SHA256_REV = '7229eab1bb426b3e002cdcff7baea9c1d2379afc4e564ca9f64ae6c3b774573d'

    def setUp(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.sourceName = self.stepClass.__name__
        return self.setup_test_build_step()

    def _setup_full_clone(self, revision: str | None = None) -> None:
        repourl = 'http://github.com/buildbot/buildbot.git'
        self.setup_step(
            self.stepClass(repourl=repourl, mode='full', method='clean'),
            {'revision': revision} if revision else None,
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.45.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clone', repourl, '.', '--progress']).exit(
                0
            ),
        )

    def _expect_sha256_checkout(self) -> None:
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', self.SHA256_REV]).exit(
                0
            ),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout(self.SHA256_REV)
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property('got_revision', self.SHA256_REV, self.sourceName)

    def test_mode_full_sha256_revision(self) -> defer.Deferred[None]:
        self._setup_full_clone(self.SHA256_REV)
        self._expect_sha256_checkout()
        return self.run_step()

    def test_mode_incremental_sha256_revision_cached(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
            ),
            {'revision': self.SHA256_REV},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.45.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '--no-lazy-fetch', 'cat-file', '-e', self.SHA256_REV],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--local', '--get', '--bool', 'buildbot.sparseCheckout'],
            ).exit(1),
        )
        self._expect_sha256_checkout()
        return self.run_step()

    @parameterized.expand([
        ('invalid_length_50', '0' * 50),
        ('non_hex_64', 'z' * 64),
        ('non_hex_40', 'g' * 40),
    ])
    def test_mode_full_invalid_revision(
        self, _name: str, bad_revision: str
    ) -> defer.Deferred[None]:
        self._setup_full_clone()
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout(bad_revision)
            .exit(0),
        )
        self.expect_outcome(result=FAILURE)
        self.expect_no_property('got_revision')
        return self.run_step()

    def test_mode_full_filters_2_26(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                filters=['tree:0'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.26.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_sparse_checkout_2_34(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sparse_checkout=['src/component'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.34.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    @parameterized.expand([
        ('progress', '1.7.1', {'progress': True}, '1.7.2'),
        ('filters', '2.26.0', {'filters': ['tree:0']}, '2.27.0'),
        ('sparse_checkout', '2.34.0', {'sparse_checkout': ['src/component']}, '2.35.0'),
    ])
    async def test_option_ignored_by_old_git_is_logged(
        self, name: str, git_version: str, kwargs: dict[str, Any], required_version: str
    ) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                **{'progress': False, **kwargs},
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout(f'git version {git_version}')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        with capturedLogs() as captured:
            await self.run_step()
        message = f"Git versions < {required_version} don't support {name}; ignoring it"
        self.assertEqual(
            [
                line
                for line in step.logs['stdio'].header.splitlines()
                if line.startswith('Git versions <')
            ],
            [message],
        )
        self.assertIn(
            (LogLevel.warn, message),
            [(event.get('log_level'), event.get('log_format')) for event in captured],
        )

    @parameterized.expand([
        ('no_revision', None, 'HEAD'),
        ('revision', 'abcdef01', 'abcdef01'),
    ])
    def test_mode_full_sparse_checkout_2_35(
        self, name: str, revision: str | None, checkout: str
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sparse_checkout=['src/component'],
            ),
            {'revision': revision} if revision else None,
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', checkout]).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clobber_sparse_checkout_with_filters(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                shallow=1,
                filters=['blob:none'],
                sparse_checkout=['src/component'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '1',
                    '--filter',
                    'blob:none',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    async def test_sparse_checkout_revision_failure_does_not_retry(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                sparse_checkout=['src/component'],
                retry=(10, 1),
            ),
            {'revision': 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        await self.run_step()

    async def test_sparse_checkout_failure_after_clone_does_not_retry(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                sparse_checkout=['src/component'],
                retry=(10, 1),
            ),
            {'revision': 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
            ).exit(128),
        )
        self.expect_outcome(result=FAILURE)
        await self.run_step()

    def test_mode_full_clean_sparse_checkout_existing_repo(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sparse_checkout=['src/component', 'docs'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'sparse-checkout', 'set', '--cone', 'src/component', 'docs'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    @parameterized.expand([
        ('set_by_buildbot', 'true', 0, True),
        ('set_by_user', '', 1, False),
    ])
    async def test_mode_full_clean_disable_sparse_checkout_existing_repo(
        self, name: str, marker_stdout: str, marker_rc: int, expect_disable: bool
    ) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
            )
        )
        disable_commands = (
            [
                ExpectShell(
                    workdir='wkdir',
                    command=['git', 'sparse-checkout', 'disable'],
                ).exit(0),
                ExpectShell(
                    workdir='wkdir',
                    command=['git', 'config', '--local', '--unset', 'buildbot.sparseCheckout'],
                ).exit(0),
            ]
            if expect_disable
            else []
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--local', '--get', '--bool', 'buildbot.sparseCheckout'],
            )
            .stdout(marker_stdout)
            .exit(marker_rc),
            *disable_commands,
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    async def test_mode_full_clean_disable_sparse_checkout_failure_keeps_marker(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--local', '--get', '--bool', 'buildbot.sparseCheckout'],
            )
            .stdout('true')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'sparse-checkout', 'disable']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        await self.run_step()

    async def test_sparse_checkout_existing_repo_uses_ssh_key(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                sparse_checkout=['src/component'],
                sshPrivateKey='sshkey',
            )
        )
        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_config = ['-c', f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"']
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.35.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *ssh_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', *ssh_config, 'sparse-checkout', 'set', '--cone', 'src/component'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', *ssh_config, 'checkout', '-f', 'FETCH_HEAD']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    @parameterized.expand([
        ('set', 0),
        ('marker', 1),
    ])
    async def test_sparse_checkout_existing_repo_failure_clobbers(
        self, name: str, failing_command: int
    ) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                sparse_checkout=['src/component'],
                retryFetch=True,
                clobberOnFailure=True,
            ),
            {'revision': 'abcdef01'},
        )
        cat_file = ['git', '--no-lazy-fetch', 'cat-file', '-e', 'abcdef01']
        sparse_commands = [
            ['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
            ['git', 'config', 'buildbot.sparseCheckout', 'true'],
        ]
        failed_update = [
            ExpectShell(workdir='wkdir', command=cat_file).exit(0),
            *[
                ExpectShell(workdir='wkdir', command=command).exit(0)
                for command in sparse_commands[:failing_command]
            ],
            ExpectShell(workdir='wkdir', command=sparse_commands[failing_command]).exit(128),
        ]
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.45.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            *failed_update,
            *failed_update,
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            *[ExpectShell(workdir='wkdir', command=command).exit(0) for command in sparse_commands],
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    def test_sparse_checkout_invalid(self) -> None:
        with self.assertRaisesConfigError("Git: sparse_checkout must be a non-empty list of paths"):
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                sparse_checkout=[],
            )

    def test_mode_full_filters_2_27(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                filters=['tree:0'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--filter',
                    'tree:0',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clean_filters_existing_repo_2_26(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                filters=['tree:0'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.26.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_fresh_filters_existing_repo_2_27(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                filters=['blob:limit=1m', 'tree:0'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.promisor'],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.partialclonefilter'],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'remote.origin.promisor', 'true'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'config',
                    'remote.origin.partialclonefilter',
                    'combine:blob:limit=1m+tree:0',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--filter',
                    'blob:limit=1m',
                    '--filter',
                    'tree:0',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_incremental_filters_existing_repo_already_configured_2_27(
        self,
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                filters=['tree:0'],
                origin='upstream',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.upstream.promisor'],
            )
            .stdout('true')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.upstream.partialclonefilter'],
            )
            .stdout('tree:0')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--filter',
                    'tree:0',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_incremental_filters_existing_repo_changed_filter_2_27(
        self,
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                filters=['tree:0'],
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.promisor'],
            )
            .stdout('true')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.partialclonefilter'],
            )
            .stdout('blob:none')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'remote.origin.promisor', 'true'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', 'remote.origin.partialclonefilter', 'tree:0'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--filter',
                    'tree:0',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    @parameterized.expand([
        ('promisor_write', 0),
        ('filter_write', 1),
    ])
    def test_mode_incremental_filters_config_write_failure_2_27(
        self, name: str, failing_write: int
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                filters=['tree:0'],
                clobberOnFailure=True,
            )
        )
        writes = [
            ['git', 'config', 'remote.origin.promisor', 'true'],
            ['git', 'config', 'remote.origin.partialclonefilter', 'tree:0'],
        ]
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.promisor'],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.partialclonefilter'],
            ).exit(1),
            *[ExpectShell(workdir='wkdir', command=w).exit(0) for w in writes[:failing_write]],
            ExpectShell(workdir='wkdir', command=writes[failing_write]).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--filter',
                    'tree:0',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    @parameterized.expand([
        ('promisor_write', 0),
        ('filter_write', 1),
    ])
    def test_mode_full_refs_branch_filters_config_write_failure_2_27(
        self, name: str, failing_write: int
    ) -> defer.Deferred[None]:
        # after a refs/ clone, a failed fetch ends the step without clobbering,
        # and so does a failed config write
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                branch='refs/changes/34/1234/1',
                filters=['tree:0'],
                clobberOnFailure=True,
            )
        )
        writes = [
            ['git', 'config', 'remote.origin.promisor', 'true'],
            ['git', 'config', 'remote.origin.partialclonefilter', 'tree:0'],
        ]
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.27.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--filter',
                    'tree:0',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.promisor'],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.partialclonefilter'],
            ).exit(1),
            *[ExpectShell(workdir='wkdir', command=w).exit(0) for w in writes[:failing_write]],
            ExpectShell(workdir='wkdir', command=writes[failing_write]).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    @parameterized.expand([
        ('equals_unescaped', 'blob:limit=1m', 'blob:limit=1m'),
        ('plus', 'sparse:oid=foo+bar', 'sparse:oid=foo%2Bbar'),
        ('percent', 'sparse:oid=foo%bar', 'sparse:oid=foo%25bar'),
        ('space', 'sparse:oid=foo bar', 'sparse:oid=foo%20bar'),
        ('reserved', 'sparse:oid=foo?bar', 'sparse:oid=foo%3Fbar'),
    ])
    def test_encode_filter_for_combine(self, name: str, filter: str, encoded_filter: str) -> None:
        step = self.stepClass(repourl='http://github.com/buildbot/buildbot.git')

        self.assertEqual(step._encodeFilterForCombine(filter), encoded_filter)

    @parameterized.expand([
        ('url', 'ssh://github.com/test/test.git', 'ssh://github.com/test/test.git'),
        (
            'url_renderable',
            Interpolate('ssh://github.com/test/test.git'),
            'ssh://github.com/test/test.git',
        ),
        ('ssh_host_and_path', 'host:path/to/git', 'ssh://host:22/path/to/git'),
        (
            'ssh_host_and_path_renderable',
            Interpolate('host:path/to/git'),
            'ssh://host:22/path/to/git',
        ),
    ])
    def test_mode_full_clean(
        self, name: str, url: str | Interpolate, pull_url: str
    ) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(repourl=url, mode='full', method='clean'))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    pull_url,
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_failure_fails_without_clobber(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    async def test_mode_full_clean_failure_clobbers_when_configured(self) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                clobberOnFailure=True,
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        await self.run_step()
        self.assertIn('git clean failed, clobbering', step.logs['stdio'].header)

    def test_mode_full_clean_retry_fetch_succeeds(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                retryFetch=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_full_clean_fetch_failure_clobbers_when_configured(self) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                clobberOnFailure=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        await self.run_step()
        self.assertIn('fetch or checkout failed, clobbering', step.logs['stdio'].header)

    def test_mode_full_clean_progress_False(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                progress=False,
                tags=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--tags',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_ssh_key_2_10(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_command_config = f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_ssh_key_2_3(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_command = f'ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.3.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_full_clean_ssh_key_1_7(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_wrapper_path = '/wrk/.bldr.wkdir.buildbot/ssh-wrapper.sh'

        # A place to store what gets read
        read = []  # type: ignore[var-annotated]

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            )
            .download_string(read.append)
            .exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        await self.run_step()

        expected = f'#!/bin/sh\nssh -o "BatchMode=yes" -i "{ssh_key_path}" "$@"\n'
        self.assertEqual(b''.join(read), unicode2bytes(expected))

    @parameterized.expand([
        ('host_key', {"sshHostKey": 'sshhostkey'}),
        ('known_hosts', {"sshKnownHosts": 'known_hosts'}),
    ])
    def test_mode_full_clean_ssh_host_key_2_10(
        self, name: str, class_params: dict[str, Any]
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
                **class_params,
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'
        ssh_command_config = (
            f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}" '
            f'-o "UserKnownHostsFile={ssh_known_hosts_path}"'
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_ssh_host_key_2_3(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'
        ssh_command = (
            f'ssh -o "BatchMode=yes" -i "{ssh_key_path}" '
            f'-o "UserKnownHostsFile={ssh_known_hosts_path}"'
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.3.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_full_clean_ssh_host_key_1_7(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
                tags=True,
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_wrapper_path = '/wrk/.bldr.wkdir.buildbot/ssh-wrapper.sh'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'

        # A place to store what gets read
        read = []  # type: ignore[var-annotated]

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            )
            .download_string(read.append)
            .exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--tags',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        await self.run_step()

        expected = (
            '#!/bin/sh\n'
            f'ssh -o "BatchMode=yes" -i "{ssh_key_path}" -o '
            f'"UserKnownHostsFile={ssh_known_hosts_path}" "$@"\n'
        )
        self.assertEqual(b''.join(read), unicode2bytes(expected))

    def test_mode_full_clean_ssh_host_key_1_7_progress(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
                progress=True,
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_wrapper_path = '/wrk/.bldr.wkdir.buildbot/ssh-wrapper.sh'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_ssh_host_key_2_10_abs_workdir(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
            ),
            want_default_work_dir=False,
        )
        workdir = '/myworkdir/workdir'
        self.build.workdir = workdir

        ssh_workdir = '/myworkdir/.bldr.workdir.buildbot'
        ssh_key_path = '/myworkdir/.bldr.workdir.buildbot/ssh-key'
        ssh_known_hosts_path = '/myworkdir/.bldr.workdir.buildbot/ssh-known-hosts'
        ssh_command_config = (
            f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}" '
            f'-o "UserKnownHostsFile={ssh_known_hosts_path}"'
        )

        self.expect_commands(
            ExpectShell(workdir=workdir, command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='/myworkdir/workdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file=f'{workdir}/.git', log_environ=True).exit(0),
            ExpectShell(workdir=workdir, command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir=workdir,
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir=workdir,
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir=workdir, command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_win32path(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            )
        )
        self.change_worker_system('nt')
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file=r'wkdir\.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file=r'wkdir\.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_win32path_ssh_key_2_10(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )
        self.change_worker_system('nt')

        ssh_workdir = '\\wrk\\.bldr.wkdir.buildbot'
        ssh_key_path = '\\wrk\\.bldr.wkdir.buildbot\\ssh-key'
        ssh_command_config = f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir\\.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file=r'wkdir\.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_win32path_ssh_key_2_3(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )
        self.change_worker_system('nt')

        ssh_workdir = '\\wrk\\.bldr.wkdir.buildbot'
        ssh_key_path = '\\wrk\\.bldr.wkdir.buildbot\\ssh-key'
        ssh_command = f'ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.3.0')
            .exit(0),
            ExpectStat(file='wkdir\\.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file=r'wkdir\.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_win32path_ssh_key_1_7(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                sshPrivateKey='sshkey',
            )
        )
        self.change_worker_system('nt')

        ssh_workdir = '\\wrk\\.bldr.wkdir.buildbot'
        ssh_key_path = '\\wrk\\.bldr.wkdir.buildbot\\ssh-key'
        ssh_wrapper_path = '\\wrk\\.bldr.wkdir.buildbot\\ssh-wrapper.sh'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectStat(file='wkdir\\.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            ).exit(0),
            ExpectStat(file=r'wkdir\.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_timeout(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                timeout=1,
                mode='full',
                method='clean',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', timeout=1, command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir', timeout=1, command=['git', 'clean', '-f', '-f', '-d']
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                timeout=1,
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', timeout=1, command=['git', 'checkout', '-f', 'FETCH_HEAD']
            ).exit(0),
            ExpectShell(workdir='wkdir', timeout=1, command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_patch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            ),
            patch=(1, 'patch'),
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x'], log_environ=True
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-diff',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-patched',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'update-index', '--refresh']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'apply', '--index', '-p', '1'],
                initial_stdin='patch',
            ).exit(0),
            ExpectRmdir(dir='wkdir/.buildbot-diff', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_incremental_patch_root(self) -> None:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental'),
            patch=(1, 'patch', 'subdir'),
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-diff',
                workdir='wkdir/subdir',
                mode=None,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-patched',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectShell(workdir='wkdir/subdir', command=['git', 'update-index', '--refresh']).exit(
                0
            ),
            ExpectShell(
                workdir='wkdir/subdir',
                command=['git', 'apply', '--index', '-p', '1'],
                initial_stdin='patch',
            ).exit(0),
            ExpectRmdir(dir='wkdir/subdir/.buildbot-diff', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir/subdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    def test_mode_full_clean_patch_worker_2_16(self) -> defer.Deferred[None]:
        self.setup_build(worker_version={'*': '2.16'})
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            ),
            patch=(1, 'patch'),
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x'], log_environ=True
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                slavedest='.buildbot-diff',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                slavedest='.buildbot-patched',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'update-index', '--refresh']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'apply', '--index', '-p', '1'],
                initial_stdin='patch',
            ).exit(0),
            ExpectRmdir(dir='wkdir/.buildbot-diff', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_patch_fail(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            ),
            patch=(1, 'patch'),
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-diff',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest='.buildbot-patched',
                workdir='wkdir',
                mode=None,
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'update-index', '--refresh']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'apply', '--index', '-p', '1'],
                initial_stdin='patch',
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        self.expect_no_property('got_revision')
        return self.run_step()

    def test_mode_full_clean_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                branch='test-branch',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'test-branch']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_tags(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                tags=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--tags',
                    "--progress",
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_non_empty_builddir(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                branch='test-branch',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files(['file1', 'file2']).exit(0),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--branch',
                    'test-branch',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_parsefail(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD'])
            .stderr("fatal: Could not parse object 'b08076bc71c7813038f2cefedff9c5b678d225a8'.\n")
            .exit(128),
        )
        self.expect_outcome(result=FAILURE)
        self.expect_no_property('got_revision')
        return self.run_step()

    def test_mode_full_clean_no_existing_repo(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clean_no_existing_repo_with_reference(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                reference='path/to/reference/repo',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--reference',
                    'path/to/reference/repo',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clean_no_existing_repo_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                branch='test-branch',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--branch',
                    'test-branch',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clean_no_existing_repo_with_origin(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                origin='foo',
                progress=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--origin',
                    'foo',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_clean_submodule(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                submodules=True,
                progress=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'foreach', '--recursive', 'git clean -f -f -d'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_submodule_remotes(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clean',
                submodules=True,
                progress=True,
                remoteSubmodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'update', '--init', '--recursive', '--remote'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'foreach', '--recursive', 'git clean -f -f -d'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_submodule_remotes(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                submodules=True,
                progress=True,
                remoteSubmodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'update', '--init', '--recursive', '--remote'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clone_fails(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),  # clone fails
        )
        self.expect_outcome(result=FAILURE, state_string="update (failure)")
        self.expect_no_property('got_revision')
        return self.run_step()

    def test_mode_full_clobber_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
                branch='test-branch',
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--branch',
                    'test-branch',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_no_branch_support_shallow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                branch='test-branch',
                shallow=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.5.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '1',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--depth',
                    '1',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'test-branch']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_no_branch_support(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                branch='test-branch',
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.5.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'clone', 'http://github.com/buildbot/buildbot.git', '.'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'test-branch']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_oldworker(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='incremental', progress=True
            )
        )
        self.get_nth_step(0).build.getWorkerCommandVersion = lambda cmd, oldversion: "2.15"  # type: ignore[method-assign, misc, union-attr]
        self.expect_commands(
            ExpectShell(workdir='wkdir', interrupt_signal='TERM', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                interrupt_signal='TERM',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                interrupt_signal='TERM',
                command=['git', 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', interrupt_signal='TERM', command=['git', 'rev-parse', 'HEAD']
            )
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='incremental', progress=True
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_version_format(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5.1')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_retry(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='incremental', retry=(0, 1)
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='test-branch',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'test-branch']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_incremental_local_branch_failure_ignored(self) -> None:
        # a local branch 'release' prevents git from creating 'release/1.0'
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='release/1.0',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'release/1.0',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'release/1.0']).exit(
                128
            ),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    @parameterized.expand([
        ('branch', 'http://github.com/buildbot/buildbot.git', '--upload-pack=touch /tmp/marker'),
        ('repourl', '--upload-pack=touch /tmp/marker', 'test-branch'),
    ])
    def test_mode_incremental_option_like_value_after_terminator(
        self, _name: str, repourl: str, branch: str
    ) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(repourl=repourl, mode='incremental', branch=branch))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'fetch', '-f', '--progress', '--', repourl, branch],
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_mode_incremental_branch_ssh_key_2_10(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='test-branch',
                sshPrivateKey='ssh-key',
                progress=True,
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_command_config = f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'checkout', '-B', 'test-branch'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_no_existing_repo_shallow_submodules(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                shallow=True,
                submodules=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '1',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'update', '--init', '--recursive', '--depth', '1'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_fresh(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='fresh'
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_fresh_clean_fails(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='fresh'
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(
                1
            ),  # clean fails -> clobber
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_full_fresh_clean_fails_submodules(self) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()
        self.assertIn('git clean failed, clobbering\n', step.logs['stdio'].header)

    @parameterized.expand([
        (
            'clean_clobber_on_failure',
            {'mode': 'full', 'method': 'clean', 'clobberOnFailure': True},
            ['clean', '-f', '-f', '-d'],
        ),
        ('fresh', {'mode': 'full', 'method': 'fresh'}, ['clean', '-f', '-f', '-d', '-x']),
        (
            'fetch_clobber_on_failure',
            {'mode': 'incremental', 'clobberOnFailure': True},
            ['fetch', '-f', '--progress', '--', 'http://github.com/buildbot/buildbot.git', 'HEAD'],
        ),
    ])
    async def test_interrupted_update_does_not_clobber(
        self, name: str, kwargs: dict[str, Any], command: list[str]
    ) -> None:
        step = self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', **kwargs)
        )
        interrupted = ExpectShell(workdir='wkdir', command=['git', *command]).exit(1)
        interrupted.interrupted = True
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            interrupted,
        )
        self.interrupt_nth_remote_command(3)
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.assertNotIn('clobbering', step.logs['stdio'].header)

    async def test_mode_incremental_clone_submodules_force_checkout(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.0.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'submodule',
                    'update',
                    '--init',
                    '--recursive',
                    '--force',
                    '--checkout',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    def test_mode_incremental_given_revision(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental'),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'cat-file', '-e', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_given_revision_not_exists(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental'),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'cat-file', '-e', 'abcdef01']).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    @parameterized.expand([
        (
            '2_44',
            '2.44.0',
            [
                arg
                for protocol in ('', 'file.', 'git.', 'http.', 'https.', 'ssh.')
                for arg in ('-c', f'protocol.{protocol}allow=never')
            ],
        ),
        ('2_45', '2.45.0', ['--no-lazy-fetch']),
    ])
    def test_mode_incremental_given_revision_not_exists_filters(
        self, name: str, version: str, cat_file_options: list[str]
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                filters=['blob:none'],
            ),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout(f'git version {version}')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.promisor'],
            )
            .stdout('true')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--get', 'remote.origin.partialclonefilter'],
            )
            .stdout('blob:none')
            .exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', *cat_file_options, 'cat-file', '-e', 'abcdef01'],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--filter',
                    'blob:none',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'config', '--local', '--get', '--bool', 'buildbot.sparseCheckout'],
            ).exit(1),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_fresh_submodule(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'foreach', '--recursive', 'git clean -f -f -d -x'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS, state_string="update")
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_fresh_submodule_git_newer_1_7_6(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.6')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'update', '--init', '--recursive', '--force'],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'foreach', '--recursive', 'git clean -f -f -d -x'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_fresh_submodule_v1_7_8(self) -> defer.Deferred[None]:
        """This tests the same as test_mode_full_fresh_submodule, but the
        "submodule update" command should be different for Git v1.7.8+."""
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.8')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'submodule',
                    'update',
                    '--init',
                    '--recursive',
                    '--force',
                    '--checkout',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'foreach', '--recursive', 'git clean -f -f -d -x'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_incremental_existing_repo_shallow_submodules(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                shallow=True,
                submodules=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.8.4')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--depth',
                    '1',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'submodule',
                    'update',
                    '--init',
                    '--recursive',
                    '--force',
                    '--checkout',
                    '--depth',
                    '1',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    def test_mode_full_clobber_shallow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                shallow=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '1',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_shallow_depth(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                shallow="100",  # type: ignore[arg-type]
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '100',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_no_shallow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clobber'
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    @parameterized.expand([
        ('no_clobber', False),
        ('clobber_on_failure', True),
    ])
    def test_mode_incremental_retryFetch(
        self, name: str, clobber_on_failure: bool
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                retryFetch=True,
                clobberOnFailure=clobber_on_failure,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_retryFetch_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                retryFetch=True,
                branch='test-branch',
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', 'test-branch']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_retryFetch_failure_clobbers(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                retryFetch=True,
                clobberOnFailure=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_clobberOnFailure(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                clobberOnFailure=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_clobberOnFailure_branch(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                clobberOnFailure=True,
                branch='test-branch',
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'test-branch',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--branch',
                    'test-branch',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_copy(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='copy'
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='source', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectCpdir(fromdir='source', todir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_copy_ssh_key_2_10(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                sshPrivateKey='sshkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.source.buildbot'
        ssh_key_path = '/wrk/.bldr.source.buildbot/ssh-key'
        ssh_command_config = f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    '-c',
                    ssh_command_config,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='source',
                command=['git', '-c', ssh_command_config, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectCpdir(fromdir='source', todir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_incremental_no_existing_repo(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_incremental_non_empty_workdir(self) -> None:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files(['file']).exit(0),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    async def test_mode_incremental_unreachable_git_dir_keeps_workdir(self) -> None:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files(['.git', 'file']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(128),
        )
        self.expect_outcome(result=FAILURE)
        await self.run_step()

    def test_mode_incremental_no_existing_repo_oldworker(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='incremental')
        )
        self.get_nth_step(0).build.getWorkerCommandVersion = lambda cmd, oldversion: "2.15"  # type: ignore[method-assign, misc, union-attr]
        self.expect_commands(
            ExpectShell(workdir='wkdir', interrupt_signal='TERM', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectShell(
                workdir='wkdir',
                interrupt_signal='TERM',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', interrupt_signal='TERM', command=['git', 'rev-parse', 'HEAD']
            )
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_given_revision(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
            ),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_revparse_failure(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
            ),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ada95a1d')  # too short
            .exit(0),
        )
        self.expect_outcome(result=FAILURE)
        self.expect_no_property('got_revision')
        return self.run_step()

    def test_mode_full_clobber_submodule(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                submodules=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clobber_submodule_revision_checkout_fails(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                submodules=True,
            ),
            {"revision": 'abcdef01'},
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_mode_full_clobber_submodule_shallow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                submodules=True,
                shallow='1',  # type: ignore[arg-type]
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--depth',
                    '1',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'submodule', 'update', '--init', '--recursive', '--depth', '1'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_repourl(self) -> None:
        with self.assertRaisesConfigError("must provide repourl"):
            self.stepClass(mode="full")

    def test_mode_full_fresh_revision(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                progress=True,
            ),
            {"revision": 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_clone_interrupted_does_not_retry(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                retry=(10, 1),
            )
        )
        clone = ExpectShell(
            workdir='wkdir',
            command=['git', 'clone', 'http://github.com/buildbot/buildbot.git', '.', '--progress'],
        ).exit(1)
        clone.interrupted = True
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            clone,
        )
        self.interrupt_nth_remote_command(3)
        self.expect_outcome(result=EXCEPTION)
        # the reactor is not advanced: waiting for a retry would hang here
        await self.run_step()

    async def test_clone_negative_retry_clones_once(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                retry=(10, -1),
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        await self.run_step()

    async def test_mode_full_fresh_retry(self) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                retry=(0, 2),
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        await self.run_step()
        for repeats in (2, 1):
            self.assertIn(
                f'Checkout failed, trying {repeats} more times after 0 seconds\n',
                step.logs['stdio'].header,
            )

    def test_mode_full_fresh_clobberOnFailure_clones_once(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='fresh',
                clobberOnFailure=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_mode_full_no_method(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='full')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_with_env(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', env={'abc': '123'}
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'], env={'abc': '123'})
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'clean', '-f', '-f', '-d', '-x'],
                env={'abc': '123'},
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                env={'abc': '123'},
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD'], env={'abc': '123'}
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'], env={'abc': '123'})
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_log_environ(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', logEnviron=False
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'], log_environ=False)
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=False).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=False).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x'], log_environ=False
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
                log_environ=False,
            ).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD'], log_environ=False
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'], log_environ=False)
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_wkdir_doesnt_exist(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(repourl='http://github.com/buildbot/buildbot.git', mode='full')
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').exit(1),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_getDescription(self) -> defer.Deferred[None]:
        # clone of: test_mode_incremental
        # only difference is to set the getDescription property

        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                getDescription=True,
            )
        )
        self.expect_commands(
            # copied from test_mode_incremental:
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            # plus this to test describe:
            ExpectShell(workdir='wkdir', command=['git', 'describe', 'HEAD'])
            .stdout('Tag-1234')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        self.expect_property('commit-description', 'Tag-1234', self.sourceName)
        return self.run_step()

    def test_getDescription_failed(self) -> defer.Deferred[None]:
        # clone of: test_mode_incremental
        # only difference is to set the getDescription property

        # this tests when 'git describe' fails; for example, there are no
        # tags in the repository

        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                getDescription=True,
            )
        )
        self.expect_commands(
            # copied from test_mode_incremental:
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            # plus this to test describe:
            ExpectShell(workdir='wkdir', command=['git', 'describe', 'HEAD'])
            .stdout('')
            .exit(128),  # error, but it's suppressed
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        self.expect_no_property('commit-description')
        return self.run_step()

    @async_to_deferred
    async def test_mode_full_method_renders_empty(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method=Interpolate('%(prop:method)s'),  # type: ignore[arg-type]
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
        )
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.assertEqual(len(self.flushLoggedErrors(ValueError)), 1)

    def test_getDescription_connection_lost(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                getDescription=True,
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'describe', 'HEAD']).error(
                error.ConnectionLost()
            ),
        )
        self.expect_outcome(result=RETRY)
        return self.run_step()

    def setup_getDescription_test(
        self,
        setup_args: dict[str, Any],
        output_args: list[str],
        expect_head: bool = True,
        codebase: str | None = None,
    ) -> None:
        # clone of: test_mode_full_clobber
        # only difference is to set the getDescription property

        kwargs = {}  # type: ignore[var-annotated]
        if codebase is not None:
            kwargs.update(codebase=codebase)

        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                progress=True,
                getDescription=setup_args,
                **kwargs,
            )
        )

        self.expect_commands(
            # copied from test_mode_full_clobber:
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            # plus this to test describe:
            ExpectShell(
                workdir='wkdir',
                command=['git', 'describe'] + output_args + (['HEAD'] if expect_head else []),
            )
            .stdout('Tag-1234')
            .exit(0),
        )

        if codebase:
            self.expect_outcome(result=SUCCESS, state_string="update " + codebase)
            self.expect_property(
                'got_revision',
                {codebase: 'f6ad368298bd941e934a41f3babc827b2aa95a1d'},
                self.sourceName,
            )
            self.expect_property('commit-description', {codebase: 'Tag-1234'}, self.sourceName)
        else:
            self.expect_outcome(result=SUCCESS, state_string="update")
            self.expect_property(
                'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
            )
            self.expect_property('commit-description', 'Tag-1234', self.sourceName)

    def test_getDescription_empty_dict(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={}, output_args=[])
        return self.run_step()

    def test_getDescription_empty_dict_with_codebase(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={}, output_args=[], codebase='baz')
        return self.run_step()

    def test_getDescription_match(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'match': 'stuff-*'}, output_args=['--match', 'stuff-*']
        )
        return self.run_step()

    def test_getDescription_match_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'match': None}, output_args=[])
        return self.run_step()

    def test_getDescription_exclude(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'exclude': 'stuff-*'}, output_args=['--exclude', 'stuff-*']
        )
        return self.run_step()

    def test_getDescription_exclude_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'exclude': None}, output_args=[])
        return self.run_step()

    def test_getDescription_tags(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'tags': True}, output_args=['--tags'])
        return self.run_step()

    def test_getDescription_tags_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'tags': False}, output_args=[])
        return self.run_step()

    def test_getDescription_all(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'all': True}, output_args=['--all'])
        return self.run_step()

    def test_getDescription_all_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'all': False}, output_args=[])
        return self.run_step()

    def test_getDescription_abbrev(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'abbrev': 7}, output_args=['--abbrev=7'])
        return self.run_step()

    def test_getDescription_abbrev_zero(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'abbrev': 0}, output_args=['--abbrev=0'])
        return self.run_step()

    def test_getDescription_abbrev_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'abbrev': False}, output_args=[])
        return self.run_step()

    def test_getDescription_dirty(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'dirty': True}, output_args=['--dirty'], expect_head=False
        )
        return self.run_step()

    def test_getDescription_dirty_empty_str(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'dirty': ''}, output_args=['--dirty'], expect_head=False
        )
        return self.run_step()

    def test_getDescription_dirty_str(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'dirty': 'foo'}, output_args=['--dirty=foo'], expect_head=False
        )
        return self.run_step()

    def test_getDescription_dirty_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'dirty': False}, output_args=[], expect_head=True
        )
        return self.run_step()

    def test_getDescription_dirty_none(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'dirty': None}, output_args=[], expect_head=True)
        return self.run_step()

    def test_getDescription_contains(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'contains': True}, output_args=['--contains'])
        return self.run_step()

    def test_getDescription_contains_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'contains': False}, output_args=[])
        return self.run_step()

    def test_getDescription_candidates(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'candidates': 7}, output_args=['--candidates=7'])
        return self.run_step()

    def test_getDescription_candidates_zero(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'candidates': 0}, output_args=['--candidates=0'])
        return self.run_step()

    def test_getDescription_candidates_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'candidates': False}, output_args=[])
        return self.run_step()

    def test_getDescription_exact_match(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'exact-match': True}, output_args=['--exact-match']
        )
        return self.run_step()

    def test_getDescription_exact_match_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'exact-match': False}, output_args=[])
        return self.run_step()

    def test_getDescription_first_parent(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'first-parent': True}, output_args=['--first-parent']
        )
        return self.run_step()

    def test_getDescription_first_parent_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'first-parent': False}, output_args=[])
        return self.run_step()

    def test_getDescription_debug(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'debug': True}, output_args=['--debug'])
        return self.run_step()

    def test_getDescription_debug_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'debug': False}, output_args=[])
        return self.run_step()

    def test_getDescription_long(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'long': True}, output_args=['--long'])
        return self.run_step()

    def test_getDescription_long_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'long': False}, output_args=[])
        return self.run_step()

    def test_getDescription_always(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'always': True}, output_args=['--always'])
        return self.run_step()

    def test_getDescription_always_false(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(setup_args={'always': False}, output_args=[])
        return self.run_step()

    def test_getDescription_lotsa_stuff(self) -> defer.Deferred[None]:
        self.setup_getDescription_test(
            setup_args={'match': 'stuff-*', 'abbrev': 6, 'exact-match': True},
            output_args=['--exact-match', '--match', 'stuff-*', '--abbrev=6'],
            codebase='baz',
        )
        return self.run_step()

    def test_config_option(self) -> defer.Deferred[None]:
        name = 'url.http://github.com.insteadOf'
        value = 'blahblah'
        self.setup_step(
            self.stepClass(
                repourl=f'{value}/buildbot/buildbot.git',
                mode='full',
                method='clean',
                config={name: value},
            )
        )
        prefix = ['git', '-c', f'{name}={value}']
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=[*prefix, '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=[*prefix, 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    *prefix,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    f'{value}/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=[*prefix, 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=[*prefix, 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_worker_connection_lost(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .error(error.ConnectionLost())
        )
        self.expect_outcome(result=RETRY, state_string="update (retry)")
        return self.run_step()

    async def _test_WorkerSetupError(self, _dovccmd: Any, step: Any, msg: Any) -> None:
        self.patch(self.stepClass, "_dovccmd", _dovccmd)
        gitStep = self.setup_step(step)

        with self.assertRaisesRegex(WorkerSetupError, msg):
            await gitStep.run_vc("branch", "revision", "patch")

    async def test_noGitCommandInstalled(self) -> None:
        @async_to_deferred
        async def _dovccmd(
            command: list[str],
            abandonOnFailure: bool = True,
            collectStdout: bool = False,
            initialStdin: str | None = None,
        ) -> str:
            """
            Simulate the case where there is no git command.
            """
            return "command not found:"

        step = self.stepClass(
            repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
        )
        msg = 'git is not installed on worker'
        await self._test_WorkerSetupError(_dovccmd, step, msg)

    async def test_gitCommandOutputShowsNoVersion(self) -> None:
        @async_to_deferred
        async def _dovccmd(
            command: list[str],
            abandonOnFailure: bool = True,
            collectStdout: bool = False,
            initialStdin: str | None = None,
        ) -> str:
            """
            Instead of outputting something like "git version 2.11",
            simulate truncated output which has no version string,
            to exercise error handling.
            """
            return "git "

        step = self.stepClass(
            repourl='http://github.com/buildbot/buildbot.git', mode='full', method='clean'
        )
        msg = 'git is not installed on worker'
        await self._test_WorkerSetupError(_dovccmd, step, msg)

    def test_config_get_description_not_dict_or_boolean(self) -> None:
        with self.assertRaisesConfigError("Git: getDescription must be a boolean or a dict."):
            self.stepClass(
                repourl="http://github.com/buildbot/buildbot.git",
                getDescription=["list"],  # type: ignore[arg-type]
            )

    def test_config_get_description_unknown_keys(self) -> None:
        with self.assertRaisesConfigError("Git: unknown getDescription keys: exact_match, tag"):
            self.stepClass(
                repourl="http://github.com/buildbot/buildbot.git",
                getDescription={'tag': True, 'always': True, 'exact_match': False},
            )

    def test_config_filters_not_list(self) -> None:
        with self.assertRaisesConfigError("Git: filters must be a list."):
            self.stepClass(
                repourl="http://github.com/buildbot/buildbot.git",
                filters='blob:none',  # type: ignore[arg-type]
            )

    def test_config_invalid_method_with_full(self) -> None:
        with self.assertRaisesConfigError("Git: invalid method for mode 'full'."):
            self.stepClass(
                repourl="http://github.com/buildbot/buildbot.git", mode='full', method='unknown'
            )

    def test_mode_full_copy_recursive(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                submodules='True',  # type: ignore[arg-type]
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='source', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='source', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='source', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectCpdir(fromdir='source', todir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_copy_recursive_fetch_fail(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                submodules='True',  # type: ignore[arg-type]
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_mode_full_copy_recursive_fetch_fail_retry_fail(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                submodules='True',  # type: ignore[arg-type]
                retryFetch=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_mode_full_copy_recursive_fetch_fail_retry_succeed(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                submodules='True',  # type: ignore[arg-type]
                retryFetch=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            # retry Fetch
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            # continue as normal
            ExpectShell(workdir='source', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='source', command=['git', 'submodule', 'sync']).exit(0),
            ExpectShell(
                workdir='source', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectCpdir(fromdir='source', todir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_mode_full_copy_recursive_fetch_fail_clobberOnFailure(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='copy',
                submodules='True',  # type: ignore[arg-type]
                clobberOnFailure=True,
            )
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200),
            ExpectStat(file='source/.git', log_environ=True).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(1),
            # clobber and re-clone the source dir here
            ExpectRmdir(dir='source', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='source',
                command=[
                    'git',
                    'clone',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='source', command=['git', 'submodule', 'update', '--init', '--recursive']
            ).exit(0),
            ExpectCpdir(fromdir='source', todir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    @parameterized.expand([
        ('', None),
        ('use_http_path', True),
        ('dont_use_http_path', False),
    ])
    def test_mode_full_clean_auth_credential(
        self, name: str, use_http_path: bool | None
    ) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='https://example.com/test/test.git',
                mode='full',
                method='clean',
                auth_credentials=('username', 'token'),
                git_credentials=GitCredentialOptions(
                    credentials=[],
                    use_http_path=use_http_path,
                ),
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        git_credential_path = '/wrk/.bldr.wkdir.buildbot/.git-credentials'

        use_http_path_arg = [
            '-c',
            'credential.helper=',
            '-c',
            f'credential.helper=store "--file={git_credential_path}"',
        ]
        if use_http_path is not None:
            use_http_path_arg.append('-c')
            if use_http_path:
                use_http_path_arg.append('credential.useHttpPath=true')
            else:
                use_http_path_arg.append('credential.useHttpPath=false')

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *use_http_path_arg,
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/test.git\nusername=username\npassword=token\n"
                ),
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *use_http_path_arg,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'https://example.com/test/test.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', *use_http_path_arg, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_git_credential(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='https://example.com/test/test.git',
                mode='full',
                method='clean',
                git_credentials=GitCredentialOptions(
                    credentials=[
                        (
                            "url=https://example.com/test/test.git\n"
                            "username=username\n"
                            "password=token\n"
                        ),
                    ],
                ),
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        git_credential_path = '/wrk/.bldr.wkdir.buildbot/.git-credentials'
        git_credentials_config_args = [
            '-c',
            'credential.helper=',
            '-c',
            f'credential.helper=store "--file={git_credential_path}"',
        ]

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *git_credentials_config_args,
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/test.git\nusername=username\npassword=token\n"
                ),
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *git_credentials_config_args,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'https://example.com/test/test.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', *git_credentials_config_args, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    def test_mode_full_clean_auth_and_git_credential(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                repourl='https://example.com/test/test.git',
                mode='full',
                method='clean',
                auth_credentials=('auth_username', 'auth_token'),
                git_credentials=GitCredentialOptions(
                    credentials=[
                        (
                            "url=https://example.com/test/submodule_test.git\n"
                            "username=username\n"
                            "password=token\n"
                        ),
                    ],
                    use_http_path=True,
                ),
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        git_credential_path = '/wrk/.bldr.wkdir.buildbot/.git-credentials'
        git_credentials_config_args = [
            '-c',
            'credential.helper=',
            '-c',
            f'credential.helper=store "--file={git_credential_path}"',
            '-c',
            'credential.useHttpPath=true',
        ]

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *git_credentials_config_args,
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/test.git\n"
                    "username=auth_username\n"
                    "password=auth_token\n"
                ),
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *git_credentials_config_args,
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/submodule_test.git\n"
                    "username=username\n"
                    "password=token\n"
                ),
            ).exit(0),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    *git_credentials_config_args,
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'https://example.com/test/test.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', *git_credentials_config_args, 'checkout', '-f', 'FETCH_HEAD'],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        self.expect_property(
            'got_revision', 'f6ad368298bd941e934a41f3babc827b2aa95a1d', self.sourceName
        )
        return self.run_step()

    async def test_mode_full_clean_git_credential_unsupported(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='https://example.com/test/test.git',
                mode='full',
                method='clean',
                git_credentials=GitCredentialOptions(
                    credentials=["url=https://example.com/test/test.git\nusername=u\npassword=p\n"]
                ),
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.8')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectMkdir(dir='/wrk/.bldr.wkdir.buildbot', log_environ=True).exit(0),
        )
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)

    async def test_mode_incremental_refs_branch(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='refs/pull/1/head',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    '--no-checkout',
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'refs/pull/1/head',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'checkout', '-B', 'refs/pull/1/head']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()

    @parameterized.expand([
        ('plain', 'test-branch', None, ['--branch', 'test-branch'], [], 0),
        (
            'sparse',
            'test-branch',
            ['src/component'],
            ['--branch', 'test-branch', '--no-checkout'],
            [
                ['git', 'sparse-checkout', 'set', '--cone', 'src/component'],
                ['git', 'config', 'buildbot.sparseCheckout', 'true'],
            ],
            0,
        ),
        (
            'refs',
            'refs/pull/1/head',
            None,
            ['--no-checkout'],
            [['git', '--no-lazy-fetch', 'cat-file', '-e', 'abcdef01']],
            0,
        ),
        ('plain_fails', 'test-branch', None, ['--branch', 'test-branch'], [], 128),
        (
            'refs_fails',
            'refs/pull/1/head',
            None,
            ['--no-checkout'],
            [['git', '--no-lazy-fetch', 'cat-file', '-e', 'abcdef01']],
            128,
        ),
    ])
    async def test_mode_full_clobber_branch_given_revision(
        self,
        name: str,
        branch: str,
        sparse_checkout: list[str] | None,
        clone_options: list[str],
        commands_before_checkout: list[list[str]],
        checkout_rc: int,
    ) -> None:
        # a clone ends on the local branch like an update, and only a failed download is retried
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='full',
                method='clobber',
                branch=branch,
                sparse_checkout=sparse_checkout,
                retry=(0, 1),
            ),
            {'revision': 'abcdef01'},
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.45.0')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'clone',
                    *clone_options,
                    'http://github.com/buildbot/buildbot.git',
                    '.',
                    '--progress',
                ],
            ).exit(0),
            *[
                ExpectShell(workdir='wkdir', command=command).exit(0)
                for command in commands_before_checkout
            ],
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'abcdef01']).exit(
                checkout_rc
            ),
        )
        if checkout_rc == 0:
            self.expect_commands(
                ExpectShell(workdir='wkdir', command=['git', 'checkout', '-B', branch]).exit(0),
                ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
                .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
                .exit(0),
            )
        self.expect_outcome(result=SUCCESS if checkout_rc == 0 else FAILURE)
        await self.run_step()

    async def test_mode_incremental_refs_branch_clone_fails_retry(self) -> None:
        step = self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='refs/pull/1/head',
                retry=(10, 1),
            )
        )
        clone = [
            'git',
            'clone',
            '--no-checkout',
            'http://github.com/buildbot/buildbot.git',
            '.',
            '--progress',
        ]
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(workdir='wkdir', command=clone).exit(128),
            ExpectRmdir(dir='wkdir', log_environ=True, timeout=1200).exit(0),
            ExpectShell(workdir='wkdir', command=clone).exit(128),
        )
        self.expect_outcome(result=FAILURE)
        d = defer.ensureDeferred(self.run_step())
        self.reactor.advance(0)
        self.reactor.advance(9)
        self.assertNoResult(d)
        self.reactor.advance(1)
        await d
        self.assertIn(
            'Checkout failed, trying 1 more times after 10 seconds\n', step.logs['stdio'].header
        )

    async def test_mode_incremental_refs_branch_fetch_fails_retry(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git',
                mode='incremental',
                branch='refs/pull/1/head',
                retry=(10, 1),
            )
        )
        clone = [
            'git',
            'clone',
            '--no-checkout',
            'http://github.com/buildbot/buildbot.git',
            '.',
            '--progress',
        ]
        fetch = [
            'git',
            'fetch',
            '-f',
            '--progress',
            '--',
            'http://github.com/buildbot/buildbot.git',
            'refs/pull/1/head',
        ]
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(1),
            ExpectListdir(dir='wkdir').files().exit(0),
            ExpectShell(workdir='wkdir', command=clone).exit(0),
            ExpectShell(workdir='wkdir', command=fetch).exit(128),
            ExpectShell(workdir='wkdir', command=fetch).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'checkout', '-B', 'refs/pull/1/head']
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        d = defer.ensureDeferred(self.run_step())
        self.reactor.advance(0)
        self.reactor.advance(10)
        await d

    @parameterized.expand([
        ('incremental', {'mode': 'incremental'}),
        ('incremental_with_method', {'mode': 'incremental', 'method': 'fresh'}),
        ('full_default_method', {'mode': 'full'}),
        ('full_fresh', {'mode': 'full', 'method': 'fresh'}),
        ('full_clean', {'mode': 'full', 'method': 'clean'}),
        ('full_clobber', {'mode': 'full', 'method': 'clobber'}),
        ('full_copy', {'mode': 'full', 'method': 'copy'}),
    ])
    def test_config_shallow_accepted(self, name: str, kwargs: dict[str, Any]) -> None:
        self.stepClass(repourl='http://github.com/buildbot/buildbot.git', shallow=True, **kwargs)

    async def test_mode_full_fresh_shallow_existing_repo(self) -> None:
        self.setup_step(
            self.stepClass(
                repourl='http://github.com/buildbot/buildbot.git', mode='full', shallow=True
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectStat(file='wkdir/.buildbot-patched', log_environ=True).exit(1),
            ExpectStat(file='wkdir/.git', log_environ=True).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'clean', '-f', '-f', '-d', '-x']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    'fetch',
                    '-f',
                    '--depth',
                    '1',
                    '--progress',
                    '--',
                    'http://github.com/buildbot/buildbot.git',
                    'HEAD',
                ],
            ).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'checkout', '-f', 'FETCH_HEAD']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'rev-parse', 'HEAD'])
            .stdout('f6ad368298bd941e934a41f3babc827b2aa95a1d')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        await self.run_step()


class TestGitPush(
    TestBuildStepMixin, config.ConfigErrorsMixin, TestReactorMixin, unittest.TestCase
):
    stepClass = git.GitPush

    def setUp(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.setup_test_reactor()
        return self.setup_test_build_step()

    @parameterized.expand([
        ('url', 'ssh://github.com/test/test.git', 'ssh://github.com/test/test.git'),
        (
            'url_renderable',
            Interpolate('ssh://github.com/test/test.git'),
            'ssh://github.com/test/test.git',
        ),
        ('host_path', 'host:path/to/git', 'ssh://host:22/path/to/git'),
        ('host_path_renderable', Interpolate('host:path/to/git'), 'ssh://host:22/path/to/git'),
    ])
    def test_push_simple(
        self, name: str, url: str | Interpolate, push_url: str
    ) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(workdir='wkdir', repourl=url, branch='testbranch'))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'push', push_url, 'testbranch']).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_force(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'

        self.setup_step(
            self.stepClass(workdir='wkdir', repourl=url, branch='testbranch', force=True)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'push', url, 'testbranch', '--force']
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_fail(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'

        self.setup_step(
            self.stepClass(workdir='wkdir', repourl=url, branch='testbranch', force=True)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'push', url, 'testbranch', '--force'])
            .stderr("error: failed to push some refs to <url>\n")
            .exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_push_ssh_key_2_10(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'

        self.setup_step(
            self.stepClass(
                workdir='wkdir', repourl=url, branch='testbranch', sshPrivateKey='sshKey'
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_command_config = f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'push', url, 'testbranch'],
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_ssh_key_2_3(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'

        self.setup_step(
            self.stepClass(
                workdir='wkdir', repourl=url, branch='testbranch', sshPrivateKey='sshKey'
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_command = f'ssh -o "BatchMode=yes" -i "{ssh_key_path}"'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.3.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'push', url, 'testbranch'],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_ssh_key_1_7(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'

        self.setup_step(
            self.stepClass(
                workdir='wkdir', repourl=url, branch='testbranch', sshPrivateKey='sshKey'
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_wrapper_path = '/wrk/.bldr.wkdir.buildbot/ssh-wrapper.sh'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'push', url, 'testbranch'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_ssh_host_key_2_10(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                repourl=url,
                branch='testbranch',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'
        ssh_command_config = (
            f'core.sshCommand=ssh -o "BatchMode=yes" -i "{ssh_key_path}" '
            f'-o "UserKnownHostsFile={ssh_known_hosts_path}"'
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.10.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', '-c', ssh_command_config, 'push', url, 'testbranch'],
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_ssh_host_key_2_3(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                repourl=url,
                branch='testbranch',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'
        ssh_command = (
            f'ssh -o "BatchMode=yes" -i "{ssh_key_path}" '
            f'-o "UserKnownHostsFile={ssh_known_hosts_path}"'
        )

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 2.3.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'push', url, 'testbranch'],
                env={'GIT_SSH_COMMAND': ssh_command},
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_ssh_host_key_1_7(self) -> defer.Deferred[None]:
        url = 'ssh://github.com/test/test.git'
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                repourl=url,
                branch='testbranch',
                sshPrivateKey='sshkey',
                sshHostKey='sshhostkey',
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        ssh_key_path = '/wrk/.bldr.wkdir.buildbot/ssh-key'
        ssh_wrapper_path = '/wrk/.bldr.wkdir.buildbot/ssh-wrapper.sh'
        ssh_known_hosts_path = '/wrk/.bldr.wkdir.buildbot/ssh-known-hosts'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.0')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_key_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_known_hosts_path,
                workdir=ssh_workdir,
                mode=0o400,
            ).exit(0),
            ExpectDownloadFile(
                blocksize=32768,
                maxsize=None,
                reader=ExpectRemoteRef(remotetransfer.StringFileReader),
                workerdest=ssh_wrapper_path,
                workdir=ssh_workdir,
                mode=0o700,
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'push', url, 'testbranch'],
                env={'GIT_SSH': ssh_wrapper_path},
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    async def test_raise_no_git(self) -> None:
        @async_to_deferred
        async def _checkFeatureSupport(self: Any) -> bool:
            return False

        url = 'ssh://github.com/test/test.git'
        step = self.stepClass(workdir='wkdir', repourl=url, branch='testbranch')
        self.patch(self.stepClass, "checkFeatureSupport", _checkFeatureSupport)
        self.setup_step(step)
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.flushLoggedErrors(WorkerSetupError)

    def test_config_fail_no_branch(self) -> None:
        with self.assertRaisesConfigError("GitPush: must provide branch"):
            self.stepClass(workdir='wkdir', repourl="url")

    @parameterized.expand([
        ('', None),
        ('use_http_path', True),
        ('dont_use_http_path', False),
    ])
    def test_push_auth_credential(
        self, name: str, use_http_path: bool | None
    ) -> defer.Deferred[None]:
        url = 'https://example.com/test/test.git'
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                repourl=url,
                branch='testbranch',
                auth_credentials=('username', 'token'),
                git_credentials=GitCredentialOptions(
                    credentials=[],
                    use_http_path=use_http_path,
                ),
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        git_credential_path = '/wrk/.bldr.wkdir.buildbot/.git-credentials'

        use_http_path_arg = []
        if use_http_path is not None:
            use_http_path_arg.append('-c')
            if use_http_path:
                use_http_path_arg.append('credential.useHttpPath=true')
            else:
                use_http_path_arg.append('credential.useHttpPath=false')

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.9')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    'credential.helper=',
                    '-c',
                    f'credential.helper=store "--file={git_credential_path}"',
                    *use_http_path_arg,
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/test.git\nusername=username\npassword=token\n"
                ),
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    'credential.helper=',
                    '-c',
                    f'credential.helper=store "--file={git_credential_path}"',
                    *use_http_path_arg,
                    'push',
                    url,
                    'testbranch',
                ],
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_push_git_credential(self) -> defer.Deferred[None]:
        url = 'https://example.com/test/test.git'
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                repourl=url,
                branch='testbranch',
                git_credentials=GitCredentialOptions(
                    credentials=[
                        (
                            "url=https://example.com/test/test.git\n"
                            "username=username\n"
                            "password=token\n"
                        ),
                    ]
                ),
            )
        )

        ssh_workdir = '/wrk/.bldr.wkdir.buildbot'
        git_credential_path = '/wrk/.bldr.wkdir.buildbot/.git-credentials'

        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.9')
            .exit(0),
            ExpectMkdir(dir=ssh_workdir, log_environ=True).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    'credential.helper=',
                    '-c',
                    f'credential.helper=store "--file={git_credential_path}"',
                    'credential',
                    'approve',
                ],
                initial_stdin=(
                    "url=https://example.com/test/test.git\nusername=username\npassword=token\n"
                ),
            ).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=[
                    'git',
                    '-c',
                    'credential.helper=',
                    '-c',
                    f'credential.helper=store "--file={git_credential_path}"',
                    'push',
                    url,
                    'testbranch',
                ],
            ).exit(0),
            ExpectRmdir(dir=ssh_workdir, log_environ=True).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()


class TestGitTag(TestBuildStepMixin, config.ConfigErrorsMixin, TestReactorMixin, unittest.TestCase):
    stepClass = git.GitTag

    def setUp(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.setup_test_reactor()
        return self.setup_test_build_step()

    def test_tag_annotated(self) -> defer.Deferred[None]:
        messages = ['msg1', 'msg2']

        self.setup_step(
            self.stepClass(workdir='wkdir', tagName='myTag', annotated=True, messages=messages)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'tag', '-a', 'myTag', '-m', 'msg1', '-m', 'msg2']
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_tag_simple(self) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(workdir='wkdir', tagName='myTag'))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'tag', 'myTag']).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_tag_force(self) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(workdir='wkdir', tagName='myTag', force=True))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'tag', 'myTag', '--force']).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_tag_fail_already_exist(self) -> defer.Deferred[None]:
        self.setup_step(self.stepClass(workdir='wkdir', tagName='myTag'))
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'tag', 'myTag'])
            .stderr("fatal: tag '%s' already exist\n")
            .exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_config_annotated_no_messages(self) -> None:
        with self.assertRaises(bbconfig.ConfigErrors):
            self.setup_step(self.stepClass(workdir='wkdir', tagName='myTag', annotated=True))

    def test_config_no_tag_name(self) -> None:
        with self.assertRaises(bbconfig.ConfigErrors):
            self.setup_step(self.stepClass(workdir='wkdir'))

    def test_config_not_annotated_but_meessages(self) -> None:
        with self.assertRaises(bbconfig.ConfigErrors):
            self.setup_step(self.stepClass(workdir='wkdir', tagName='myTag', messages=['msg']))

    def test_config_annotated_message_not_list(self) -> None:
        with self.assertRaises(bbconfig.ConfigErrors):
            self.setup_step(
                self.stepClass(workdir='wkdir', tagName='myTag', annotated=True, messages="msg")  # type: ignore[arg-type]
            )

    async def test_raise_no_git(self) -> None:
        @async_to_deferred
        async def _checkFeatureSupport(self: Any) -> bool:
            return False

        step = self.stepClass(workdir='wdir', tagName='myTag')
        self.patch(self.stepClass, "checkFeatureSupport", _checkFeatureSupport)
        self.setup_step(step)
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.flushLoggedErrors(WorkerSetupError)


class TestGitCommit(
    TestBuildStepMixin, config.ConfigErrorsMixin, TestReactorMixin, unittest.TestCase
):
    stepClass = git.GitCommit

    def setUp(self) -> defer.Deferred[None]:  # type: ignore[override]
        self.setup_test_reactor()
        self.message_list = ['my commit', '42']
        self.path_list = ['file1.txt', 'file2.txt']

        return self.setup_test_build_step()

    def test_add_fail(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(workdir='wkdir', paths=self.path_list, messages=self.message_list)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_commit(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(workdir='wkdir', paths=self.path_list, messages=self.message_list)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'commit', '-m', 'my commit', '-m', '42']
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_commit_noverify(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir', paths=self.path_list, messages=self.message_list, no_verify=True
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'commit', '-m', 'my commit', '-m', '42', '--no-verify'],
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_commit_empty_disallow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                paths=self.path_list,
                messages=self.message_list,
                emptyCommits='disallow',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'commit', '-m', 'my commit', '-m', '42']
            ).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_commit_empty_allow(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                paths=self.path_list,
                messages=self.message_list,
                emptyCommits='create-empty-commit',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(
                workdir='wkdir',
                command=['git', 'commit', '-m', 'my commit', '-m', '42', '--allow-empty'],
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_commit_empty_ignore_withcommit(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                paths=self.path_list,
                messages=self.message_list,
                emptyCommits='ignore',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'status', '--porcelain=v1'])
            .stdout('MM file2.txt\n?? file3.txt')
            .exit(0),
            ExpectShell(
                workdir='wkdir', command=['git', 'commit', '-m', 'my commit', '-m', '42']
            ).exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_commit_empty_ignore_withoutcommit(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                paths=self.path_list,
                messages=self.message_list,
                emptyCommits='ignore',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'status', '--porcelain=v1'])
            .stdout('?? file3.txt')
            .exit(0),
        )
        self.expect_outcome(result=SUCCESS)
        return self.run_step()

    def test_commit_empty_ignore_witherror(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(
                workdir='wkdir',
                paths=self.path_list,
                messages=self.message_list,
                emptyCommits='ignore',
            )
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('refs/head/myBranch')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'add', 'file1.txt', 'file2.txt']).exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'status', '--porcelain=v1']).exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_detached_head(self) -> defer.Deferred[None]:
        self.setup_step(
            self.stepClass(workdir='wkdir', paths=self.path_list, messages=self.message_list)
        )
        self.expect_commands(
            ExpectShell(workdir='wkdir', command=['git', '--version'])
            .stdout('git version 1.7.5')
            .exit(0),
            ExpectShell(workdir='wkdir', command=['git', 'symbolic-ref', 'HEAD'])
            .stdout('')
            .exit(1),
        )
        self.expect_outcome(result=FAILURE)
        return self.run_step()

    def test_config_no_files_arg(self) -> None:
        with self.assertRaisesConfigError("GitCommit: must provide paths"):
            self.stepClass(workdir='wkdir', messages=self.message_list)

    def test_config_files_not_a_list(self) -> None:
        with self.assertRaisesConfigError("GitCommit: paths must be a list"):
            self.stepClass(workdir='wkdir', paths="test.txt", messages=self.message_list)  # type: ignore[arg-type]

    def test_config_no_messages_arg(self) -> None:
        with self.assertRaisesConfigError("GitCommit: must provide messages"):
            self.stepClass(workdir='wkdir', paths=self.path_list)

    def test_config_messages_not_a_list(self) -> None:
        with self.assertRaisesConfigError("GitCommit: messages must be a list"):
            self.stepClass(workdir='wkdir', paths=self.path_list, messages="my message")  # type: ignore[arg-type]

    async def test_raise_no_git(self) -> None:
        @async_to_deferred
        async def _checkFeatureSupport(self: Any) -> bool:
            return False

        step = self.stepClass(workdir='wkdir', paths=self.path_list, messages=self.message_list)
        self.patch(self.stepClass, "checkFeatureSupport", _checkFeatureSupport)
        self.setup_step(step)
        self.expect_outcome(result=EXCEPTION)
        await self.run_step()
        self.flushLoggedErrors(WorkerSetupError)
