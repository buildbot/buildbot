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

import base64
import json
import sys
from typing import TYPE_CHECKING

from parameterized import parameterized
from twisted.internet import defer
from twisted.trial import unittest

from buildbot.clients import tryclient
from buildbot.util import bytes2unicode

if TYPE_CHECKING:
    from buildbot.util.twisted import InlineCallbacksType


class createJobfile(unittest.TestCase):
    def makeNetstring(self, *strings: str) -> str:
        return ''.join([f'{len(s)}:{s},' for s in strings])

    # versions 1-4 are deprecated and not produced by the try client

    def test_createJobfile_v5(self) -> None:
        jobid = '123-456'
        branch = 'branch'
        baserev = 'baserev'
        patch_level = 0
        patch_body = b'diff...'
        repository = 'repo'
        project = 'proj'
        who = 'someuser'
        comment = 'insightful comment'
        builderNames = ['runtests']
        properties = {'foo': 'bar'}
        job = tryclient.createJobfile(
            jobid,
            branch,
            baserev,
            patch_level,
            patch_body,
            repository,
            project,
            who,
            comment,
            builderNames,
            properties,
        )
        jobstr = self.makeNetstring(
            '5',
            json.dumps({
                'jobid': jobid,
                'branch': branch,
                'baserev': baserev,
                'patch_level': patch_level,
                'repository': repository,
                'project': project,
                'who': who,
                'comment': comment,
                'builderNames': builderNames,
                'properties': properties,
                'patch_body': bytes2unicode(patch_body),
            }),
        )
        self.assertEqual(job, jobstr)

    def test_createJobfile_v6(self) -> None:
        jobid = '123-456'
        branch = 'branch'
        baserev = 'baserev'
        patch_level = 0
        patch_body = b'diff...\xff'
        repository = 'repo'
        project = 'proj'
        who = 'someuser'
        comment = 'insightful comment'
        builderNames = ['runtests']
        properties = {'foo': 'bar'}
        job = tryclient.createJobfile(
            jobid,
            branch,
            baserev,
            patch_level,
            patch_body,
            repository,
            project,
            who,
            comment,
            builderNames,
            properties,
        )
        jobstr = self.makeNetstring(
            '6',
            json.dumps({
                'jobid': jobid,
                'branch': branch,
                'baserev': baserev,
                'patch_level': patch_level,
                'repository': repository,
                'project': project,
                'who': who,
                'comment': comment,
                'builderNames': builderNames,
                'properties': properties,
                'patch_body_base64': bytes2unicode(base64.b64encode(patch_body)),
            }),
        )
        self.assertEqual(job, jobstr)

    def test_SourceStampExtractor_readPatch(self) -> None:
        sse = tryclient.GitExtractor(None, None, None)  # type: ignore[arg-type]
        for patchlevel, diff in enumerate((None, "", b"")):
            sse.readPatch(diff, patchlevel)
            self.assertEqual(sse.patch, (patchlevel, None))
        sse.readPatch(b"diff schmiff blah blah blah", 23)
        self.assertEqual(sse.patch, (23, b"diff schmiff blah blah blah"))

    def test_GitExtractor_fixBranch(self) -> None:
        sse = tryclient.GitExtractor(None, "origin/master", None)  # type: ignore[arg-type]
        self.assertEqual(sse.branch, "origin/master")
        sse.fixBranch(b'origi\n')
        self.assertEqual(sse.branch, "origin/master")
        sse.fixBranch(b'origin\n')
        self.assertEqual(sse.branch, "master")

    def test_GitExtractor_override_baserev(self) -> None:
        sse = tryclient.GitExtractor(None, None, None)  # type: ignore[arg-type]
        sse.override_baserev(b"23ae367063327b79234e081f396ecbc\n")
        self.assertEqual(sse.baserev, "23ae367063327b79234e081f396ecbc")

    @defer.inlineCallbacks
    def test_GitExtractor_parseStatus_sha1_and_sha256(self) -> InlineCallbacksType[None]:
        for rev in (b"a" * 40, b"b" * 64):
            for suffix in (b" commit message\n", b""):
                sse = tryclient.GitExtractor(".", None, None)
                self.patch(sse, "readConfig", lambda: defer.succeed(b""))
                self.patch(sse, "parseTrackingBranch", lambda _cfg: defer.succeed(None))
                yield sse.parseStatus(b"* main " + rev + suffix)
                self.assertEqual(sse.branch, b"main")
                self.assertEqual(sse.baserev, rev)

    @parameterized.expand([
        ("too_short_sha1", b"a" * 39),
        ("too_long_sha1", b"b" * 41),
        ("too_short_sha256", b"c" * 63),
        ("too_long_sha256", b"d" * 65),
        ("invalid_suffix_sha1", b"e" * 40 + b"z"),
        ("invalid_suffix_sha256", b"f" * 64 + b"z"),
    ])
    @defer.inlineCallbacks
    def test_GitExtractor_parseStatus_rejects_malformed_hashes(
        self, _name: str, bad_rev: bytes
    ) -> InlineCallbacksType[None]:
        sse = tryclient.GitExtractor(".", None, None)
        self.patch(tryclient, "output", lambda _msg: None)
        with self.assertRaises(SystemExit):
            yield sse.parseStatus(b"* main " + bad_rev + b" commit message\n")

    @parameterized.expand([
        (
            "svn",
            tryclient.SVNExtractor,
            b"M              42   foo.c\nStatus against revision:     42\n",
            [["status", "-u"], ["diff", "-r42"]],
            "42",
        ),
        (
            "bzr",
            tryclient.BzrExtractor,
            b"42 joe@example.com-20260102-abc\n",
            [
                ["revision-info", "-rsubmit:"],
                ["diff", "-rrevid:joe@example.com-20260102-abc.."],
            ],
            "revid:joe@example.com-20260102-abc",
        ),
    ])
    @defer.inlineCallbacks
    def test_extractor_revision(
        self,
        _name: str,
        extractor: type[tryclient.SourceStampExtractor],
        revision_output: bytes,
        expected_commands: list[list[str]],
        expected_revision: str,
    ) -> InlineCallbacksType[None]:
        self.patch(tryclient, "which", lambda name: [name])
        sse = extractor(".", None, None)
        outputs = [revision_output, b"the diff"]
        commands: list[list[str]] = []

        def dovc(cmd: list[str]) -> defer.Deferred[bytes]:
            commands.append(cmd)
            return defer.succeed(outputs.pop(0))

        self.patch(sse, "dovc", dovc)
        ss = yield sse.get()
        self.assertEqual(commands, expected_commands)
        self.assertEqual(ss.revision, expected_revision)
        self.assertEqual(ss.patch, (0, b"the diff"))

    class RemoteTryPP_TestStream:
        def __init__(self) -> None:
            self.writes: list[bytes] = []
            self.is_open = True

        def write(self, data: bytes) -> None:
            assert self.is_open
            self.writes.append(data)

        def closeStdin(self) -> None:
            assert self.is_open
            self.is_open = False

    def test_RemoteTryPP_encoding(self) -> None:
        rmt = tryclient.RemoteTryPP("job")
        self.assertTrue(isinstance(rmt.job, str))
        test_transport = self.RemoteTryPP_TestStream()
        rmt.transport = test_transport  # type: ignore[assignment]
        rmt.connectionMade()
        self.assertFalse(test_transport.is_open)
        self.assertEqual(len(test_transport.writes), 1)
        self.assertFalse(isinstance(test_transport.writes[0], str))
        for streamname in "out", "err":
            sys_streamattr = "std" + streamname
            rmt_methodattr = streamname + "Received"
            teststream = self.RemoteTryPP_TestStream()
            saved_stream = getattr(sys, sys_streamattr)
            try:
                setattr(sys, sys_streamattr, teststream)
                getattr(rmt, rmt_methodattr)(b"data")
            finally:
                setattr(sys, sys_streamattr, saved_stream)
            self.assertEqual(len(teststream.writes), 1)
            self.assertTrue(isinstance(teststream.writes[0], str))
