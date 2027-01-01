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
from twisted.trial import unittest

from buildbot.test.util import config
from buildbot.util.git import GitMixin
from buildbot.util.git import check_ssh_config
from buildbot.util.git import ensureSshKeyNewline
from buildbot.util.git import escapeShellArgIfNeeded
from buildbot.util.git import getSshKnownHostsContents
from buildbot.util.git import obfuscate_url_userinfo
from buildbot.util.git import scp_style_to_url_syntax


class TestEscapeShellArgIfNeeded(unittest.TestCase):
    def assert_escapes(self, arg: str) -> None:
        escaped = f'"{arg}"'
        self.assertEqual(escapeShellArgIfNeeded(arg), escaped)

    def assert_does_not_escape(self, arg: str) -> None:
        self.assertEqual(escapeShellArgIfNeeded(arg), arg)

    def test_empty(self) -> None:
        self.assert_escapes('')

    def test_spaces(self) -> None:
        self.assert_escapes(' ')
        self.assert_escapes('a ')
        self.assert_escapes(' a')
        self.assert_escapes('a b')

    def test_special(self) -> None:
        self.assert_escapes('a=b')
        self.assert_escapes('a%b')
        self.assert_escapes('a(b')
        self.assert_escapes('a[b')

    def test_no_escape(self) -> None:
        self.assert_does_not_escape('abc')
        self.assert_does_not_escape('a_b')
        self.assert_does_not_escape('-opt')
        self.assert_does_not_escape('--opt')


class TestObfuscateUrlUserinfo(unittest.TestCase):
    @parameterized.expand([
        ('no_userinfo', 'https://github.com/buildbot/buildbot.git', None),
        (
            'http_password',
            'https://user:secret@example.com/repo.git?x=1#ref',
            'https://XXXXXX@example.com/repo.git?x=1#ref',
        ),
        (
            'http_token_only',
            'https://token@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        ('ssh_username_only', 'ssh://git@example.com:22/repo.git', None),
        (
            'ssh_password',
            'ssh://user:secret@example.com/repo.git',
            'ssh://XXXXXX@example.com/repo.git',
        ),
        (
            'ssh_encoded_colon',
            'ssh://user%3Apass@example.com/repo.git',
            'ssh://XXXXXX@example.com/repo.git',
        ),
        ('ssh_double_encoded_colon', 'ssh://user%253Apass@example.com/repo.git', None),
        (
            'at_in_password',
            'https://user:p@ss@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'bracket_in_password',
            'https://user:pa]ss@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'http_hash_in_password',
            'https://user:pa#ss@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'http_question_mark_in_password',
            'https://user:pa?ss@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'http_hash_in_token',
            'https://tok#en@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'http_at_and_hash_in_password',
            'https://user:p@s#s@example.com/repo.git',
            'https://XXXXXX@example.com/repo.git',
        ),
        (
            'http_three_slashes',
            'https:///user:secret@example.com/repo.git',
            'https:///XXXXXX@example.com/repo.git',
        ),
        (
            'ftp_three_slashes',
            'ftp:///user:secret@example.com/repo.git',
            'ftp:///XXXXXX@example.com/repo.git',
        ),
        (
            'upper_case_three_slashes',
            'HTTPS:///user:secret@example.com/repo.git',
            'HTTPS:///XXXXXX@example.com/repo.git',
        ),
        ('http_four_slashes', 'https:////user:secret@example.com/repo.git', None),
        (
            'ipv6_host',
            'https://user:secret@[::1]:8080/repo.git',
            'https://XXXXXX@[::1]:8080/repo.git',
        ),
        ('at_in_path', 'https://example.com/user@host/repo.git', None),
        (
            'remote_helper_prefix',
            '9helper::https://user:secret@example.com/repo.git',
            '9helper::https://XXXXXX@example.com/repo.git',
        ),
        ('git_plus_ssh_username_only', 'git+ssh://git@example.com/repo.git', None),
        (
            'ssh_question_mark_in_password',
            'ssh://user:pa?ss@example.com/repo.git',
            'ssh://XXXXXX@example.com/repo.git',
        ),
        (
            'git_plus_ssh_hash_in_password',
            'git+ssh://user:pa#ss@example.com/repo.git',
            'git+ssh://XXXXXX@example.com/repo.git',
        ),
        ('ssh_question_mark_in_username', 'ssh://us?er@example.com/repo.git', None),
        (
            'http_at_after_query',
            'https://user:secret@example.com?x=a@b/c',
            'https://XXXXXX@b/c',
        ),
        ('ftps_at_after_fragment', 'ftps://example.com#a@b/c', 'ftps://XXXXXX@b/c'),
        ('file_at_in_path', 'file:///team@org/repo.git', None),
        ('scp_style', 'git@example.com:buildbot/buildbot.git', None),
        ('local_path', '/srv/repos/buildbot.git', None),
        ('not_a_string', 5, None),
    ])
    def test_obfuscation(self, name: str, url: Any, obfuscated: str | None) -> None:
        expected = url if obfuscated is None else ('obfuscated', url, obfuscated)
        self.assertEqual(obfuscate_url_userinfo(url), expected)


class TestSetUpGit(config.ConfigErrorsMixin, unittest.TestCase):
    @parameterized.expand([
        ('no_keys', None, None, None, None),
        ('only_private_key', 'key', None, None, None),
        ('private_key_host_key', 'key', 'host', None, None),
        ('private_key_known_hosts', 'key', None, 'hosts', None),
        (
            'no_private_key_host_key',
            None,
            'host',
            None,
            'sshPrivateKey must be provided in order use sshHostKey',
        ),
        (
            'no_private_key_known_hosts',
            None,
            None,
            'hosts',
            'sshPrivateKey must be provided in order use sshKnownHosts',
        ),
        (
            'both_host_key_known_hosts',
            'key',
            'host',
            'hosts',
            'only one of sshKnownHosts and sshHostKey can be provided',
        ),
    ])
    def test_config(
        self,
        name: str,
        private_key: str | None,
        host_key: str | None,
        known_hosts: str | None,
        config_error: str | None,
    ) -> None:
        if config_error is None:
            check_ssh_config(
                'TestSetUpGit',
                private_key,
                host_key,
                known_hosts,
            )
        else:
            with self.assertRaisesConfigError(config_error):
                check_ssh_config(
                    'TestSetUpGit',
                    private_key,
                    host_key,
                    known_hosts,
                )


class TestParseGitFeatures(GitMixin, unittest.TestCase):
    def setUp(self) -> None:
        self.setupGit()

    def test_no_output(self) -> None:
        self.parseGitFeatures('')
        self.assertFalse(self.gitInstalled)
        self.assertFalse(self.supportsBranch)
        self.assertFalse(self.supportsSubmoduleForce)
        self.assertFalse(self.supportsSubmoduleCheckout)
        self.assertFalse(self.supportsSshPrivateKeyAsEnvOption)
        self.assertFalse(self.supportsSshPrivateKeyAsConfigOption)
        self.assertFalse(self.supports_lsremote_symref)
        self.assertFalse(self.supports_credential_store)

    def test_git_noversion(self) -> None:
        self.parseGitFeatures('git')
        self.assertFalse(self.gitInstalled)
        self.assertFalse(self.supportsBranch)
        self.assertFalse(self.supportsSubmoduleForce)
        self.assertFalse(self.supportsSubmoduleCheckout)
        self.assertFalse(self.supportsSshPrivateKeyAsEnvOption)
        self.assertFalse(self.supportsSshPrivateKeyAsConfigOption)
        self.assertFalse(self.supports_lsremote_symref)
        self.assertFalse(self.supports_credential_store)

    def test_git_zero_version(self) -> None:
        self.parseGitFeatures('git version 0.0.0')
        self.assertTrue(self.gitInstalled)
        self.assertFalse(self.supportsBranch)
        self.assertFalse(self.supportsSubmoduleForce)
        self.assertFalse(self.supportsSubmoduleCheckout)
        self.assertFalse(self.supportsSshPrivateKeyAsEnvOption)
        self.assertFalse(self.supportsSshPrivateKeyAsConfigOption)
        self.assertFalse(self.supports_lsremote_symref)
        self.assertFalse(self.supports_credential_store)

    def test_git_2_10_0(self) -> None:
        self.parseGitFeatures('git version 2.10.0')
        self.assertTrue(self.gitInstalled)
        self.assertTrue(self.supportsBranch)
        self.assertTrue(self.supportsSubmoduleForce)
        self.assertTrue(self.supportsSubmoduleCheckout)
        self.assertTrue(self.supportsSshPrivateKeyAsEnvOption)
        self.assertTrue(self.supportsSshPrivateKeyAsConfigOption)
        self.assertTrue(self.supports_lsremote_symref)
        self.assertTrue(self.supports_credential_store)
        self.assertFalse(self.supports_object_format)

    def test_git_2_26_0(self) -> None:
        self.parseGitFeatures('git version 2.26.0')
        self.assertTrue(self.gitInstalled)
        self.assertFalse(self.supports_object_format)

    def test_git_2_27_0(self) -> None:
        self.parseGitFeatures('git version 2.27.0')
        self.assertTrue(self.gitInstalled)
        self.assertTrue(self.supports_object_format)

    def test_reparse_resets_flags_on_downgrade(self) -> None:
        self.parseGitFeatures('git version 2.45.0')
        self.assertTrue(self.gitInstalled)
        self.assertTrue(self.supportsFilters)
        self.assertTrue(self.supports_sparse_checkout)
        self.assertTrue(self.supports_no_lazy_fetch)

        self.parseGitFeatures('git version 2.10.0')
        self.assertTrue(self.gitInstalled)
        self.assertTrue(self.supportsSshPrivateKeyAsConfigOption)
        self.assertFalse(self.supportsFilters)
        self.assertFalse(self.supports_sparse_checkout)
        self.assertFalse(self.supports_no_lazy_fetch)

    def test_reparse_resets_flags_on_invalid_version(self) -> None:
        self.parseGitFeatures('git version 2.45.0')
        self.assertTrue(self.gitInstalled)
        self.assertTrue(self.supports_no_lazy_fetch)

        self.parseGitFeatures('')
        self.assertFalse(self.gitInstalled)
        self.assertFalse(self.supportsBranch)
        self.assertFalse(self.supports_no_lazy_fetch)


class TestAdjustCommandParamsForSshPrivateKey(GitMixin, unittest.TestCase):
    def test_throws_when_wrapper_not_given(self) -> None:
        self.gitInstalled = True

        command: list[str] = []
        env: dict[str, str] = {}
        with self.assertRaises(RuntimeError):
            self.setupGit()
            self.adjustCommandParamsForSshPrivateKey(command, env, 'path/to/key')


class TestGetSshKnownHostsContents(unittest.TestCase):
    def test(self) -> None:
        key = 'ssh-rsa AAAA<...>WsHQ=='

        expected = '* ssh-rsa AAAA<...>WsHQ=='
        self.assertEqual(expected, getSshKnownHostsContents(key))


class TestensureSshKeyNewline(unittest.TestCase):
    def setUp(self) -> None:
        self.sshGoodPrivateKey = """-----BEGIN SSH PRIVATE KEY-----
base64encodedkeydata
-----END SSH PRIVATE KEY-----
"""
        self.sshMissingNewlinePrivateKey = """-----BEGIN SSH PRIVATE KEY-----
base64encodedkeydata
-----END SSH PRIVATE KEY-----"""

    def test_good_key(self) -> None:
        """Don't break good keys"""
        self.assertEqual(self.sshGoodPrivateKey, ensureSshKeyNewline(self.sshGoodPrivateKey))

    def test_missing_newline(self) -> None:
        """Add missing newline to stripped keys"""
        self.assertEqual(
            self.sshGoodPrivateKey, ensureSshKeyNewline(self.sshMissingNewlinePrivateKey)
        )


class TestScpStyleToUrlSyntax(unittest.TestCase):
    @parameterized.expand([
        ('normal_url', 'ssh://path/to/git', 'ssh://path/to/git'),
        ('unix_path', '/path/to/git', '/path/to/git'),
        ('windows_path', 'C:\\path\\to\\git', 'C:\\path\\to\\git'),
        ('scp_path', 'host:path/to/git', 'ssh://host:23/path/to/git'),
    ])
    def test(self, name: str, url: str, expected: str) -> None:
        self.assertEqual(scp_style_to_url_syntax(url, port=23), expected)
