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
    from collections.abc import Callable
    from typing import Any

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


class FakeReactor:
    """Calls `on_run` instead of running an event loop and records whether it was stopped"""

    def __init__(self, on_run: Callable[[], Any]) -> None:
        self.on_run = on_run
        self.stopped = False

    def run(self) -> None:
        self.on_run()

    def stop(self) -> None:
        self.stopped = True


class TestTryRun(unittest.TestCase):
    def run_try(self, create_job: Callable[[], Any]) -> int | str | None:
        # run_impl() continues only once the reactor is running
        started: defer.Deferred[None] = defer.Deferred()
        reactor = FakeReactor(lambda: started.callback(None))
        self.patch(tryclient, 'fireEventually', lambda _: started)
        self.patch(tryclient, 'reactor', reactor)
        self.patch(tryclient, 'output', lambda *_: None)

        client = tryclient.Try({'connect': 'pb'})
        self.patch(client, 'createJob', create_job)
        self.patch(client, 'deliverJob', lambda: defer.succeed(None))

        with self.assertRaises(SystemExit) as cm:
            client.run()
        self.assertTrue(reactor.stopped)
        return cm.exception.code

    def test_success(self) -> None:
        self.assertEqual(self.run_try(lambda: defer.succeed(None)), 0)

    def test_failure(self) -> None:
        exitcode = self.run_try(lambda: defer.fail(RuntimeError('oh noes')))
        self.assertEqual(exitcode, 1)
        # the error is reported exactly once
        self.assertEqual(len(self.flushLoggedErrors(RuntimeError)), 1)

    def test_system_exit(self) -> None:
        self.assertEqual(self.run_try(lambda: sys.exit(3)), 3)
