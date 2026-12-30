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
from unittest import mock

from twisted.internet import defer
from twisted.internet import reactor
from twisted.trial import unittest

from buildbot.process import log
from buildbot.test import fakedb
from buildbot.test.fake import fakemaster
from buildbot.test.fake import logfile as fakelogfile
from buildbot.test.reactor import TestReactorMixin
from buildbot.test.util import interfaces

if TYPE_CHECKING:
    from collections.abc import Callable

    from buildbot.process.log import PlainLog
    from buildbot.process.log import StreamLog


class Tests(TestReactorMixin, unittest.TestCase):
    async def setUp(self) -> None:  # type: ignore[override]
        self.setup_test_reactor()
        self.master = await fakemaster.make_master(self, wantData=True)

        master_id = fakedb.FakeDBConnector.MASTER_ID
        await self.master.db.insert_test_data([
            fakedb.Master(id=master_id),
            fakedb.Worker(id=47),
            fakedb.Buildset(id=20),
            fakedb.Builder(id=80, name='b1'),
            fakedb.BuildRequest(id=41, buildsetid=20, builderid=80),
            fakedb.Build(
                id=30, buildrequestid=41, number=7, masterid=master_id, builderid=80, workerid=47
            ),
            fakedb.Step(id=27, buildid=30, number=1, name='make'),
        ])

    async def makeLog(
        self,
        type: str,
        logEncoding: str = 'utf-8',
        cleanup_text: Callable[[str], str] | None = None,
    ) -> log.Log:
        logid = await self.master.data.updates.addLog(stepid=27, name='testlog', type=str(type))
        return log.Log.new(self.master, 'testlog', type, logid, logEncoding, cleanup_text)

    async def test_creation(self) -> None:
        for type in 'ths':
            await self.makeLog(type)

    def test_logDecodeFunctionFromConfig(self) -> None:
        otilde = '\u00f5'
        otilde_utf8 = otilde.encode('utf-8')
        otilde_latin1 = otilde.encode('latin1')
        invalid_utf8 = b'\xff'
        replacement = '\ufffd'

        f = log.Log._decoderFromString('latin-1')
        self.assertEqual(f(otilde_latin1), otilde)

        f = log.Log._decoderFromString('utf-8')
        self.assertEqual(f(otilde_utf8), otilde)
        self.assertEqual(f(invalid_utf8), replacement)

        f = log.Log._decoderFromString(lambda s: str(s[::-1]))
        self.assertEqual(f('abc'), 'cba')  # type: ignore[arg-type]

    async def test_updates_plain(self) -> None:
        _log = await self.makeLog('t')

        _log.addContent('hello\n')  # type: ignore[attr-defined]
        _log.addContent('hello ')  # type: ignore[attr-defined]
        _log.addContent('cruel ')  # type: ignore[attr-defined]
        _log.addContent('world\nthis is a second line')  # type: ignore[attr-defined]  # unfinished
        await _log.finish()

        log_data = await self.master.data.get(('logs', _log.logid))
        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))

        self.assertEqual(
            log_data,
            {
                'complete': True,
                'logid': 1,
                'name': 'testlog',
                'num_lines': 3,
                'slug': 'testlog',
                'stepid': 27,
                'type': 't',
            },
        )
        self.assertEqual(
            log_content['content'], 'hello\nhello cruel world\nthis is a second line\n'
        )

    async def test_updates_different_encoding(self) -> None:
        _log = await self.makeLog('t', logEncoding='latin-1')
        # 0xa2 is latin-1 encoding for CENT SIGN
        _log.addContent('$ and \xa2\n')  # type: ignore[attr-defined]
        await _log.finish()

        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))
        self.assertEqual(log_content['content'], '$ and \N{CENT SIGN}\n')

    async def test_updates_unicode_input(self) -> None:
        _log = await self.makeLog('t', logEncoding='something-invalid')
        _log.addContent('\N{SNOWMAN}\n')  # type: ignore[attr-defined]
        await _log.finish()

        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))
        self.assertEqual(log_content['content'], '\N{SNOWMAN}\n')

    async def test_subscription_plain(self) -> None:
        _log = await self.makeLog('t')
        calls = []
        _log.subscribe(lambda stream, content: calls.append((stream, content)))
        self.assertEqual(calls, [])

        await _log.addContent('hello\n')  # type: ignore[attr-defined]
        self.assertEqual(calls, [(None, 'hello\n')])
        calls = []

        await _log.addContent('hello ')  # type: ignore[attr-defined]
        self.assertEqual(calls, [])
        await _log.addContent('cruel ')  # type: ignore[attr-defined]
        self.assertEqual(calls, [])
        await _log.addContent('world\nthis is a second line\n')  # type: ignore[attr-defined]
        self.assertEqual(calls, [(None, 'hello cruel world\nthis is a second line\n')])
        calls = []

        await _log.finish()
        self.assertEqual(calls, [(None, None)])

    async def test_subscription_unsubscribe(self) -> None:
        _log = await self.makeLog('t')
        sub_fn = mock.Mock()
        sub = _log.subscribe(sub_fn)
        sub.unsubscribe()
        await _log.finish()
        sub_fn.assert_not_called()

    async def test_subscription_stream(self) -> None:
        _log = await self.makeLog('s')
        calls = []
        _log.subscribe(lambda stream, content: calls.append((stream, content)))
        self.assertEqual(calls, [])

        await _log.addStdout('hello\n')  # type: ignore[attr-defined]
        self.assertEqual(calls, [('o', 'hello\n')])
        calls = []

        await _log.addStdout('hello ')  # type: ignore[attr-defined]
        self.assertEqual(calls, [])
        await _log.addStdout('cruel ')  # type: ignore[attr-defined]
        self.assertEqual(calls, [])
        await _log.addStderr('!!\n')  # type: ignore[attr-defined]
        self.assertEqual(calls, [('e', '!!\n')])
        calls = []

        await _log.addHeader('**\n')  # type: ignore[attr-defined]
        self.assertEqual(calls, [('h', '**\n')])
        calls = []

        await _log.addStdout('world\nthis is a second line')  # type: ignore[attr-defined]  # unfinished
        self.assertEqual(calls, [('o', 'hello cruel world\n')])
        calls = []

        await _log.finish()
        self.assertEqual(calls, [('o', 'this is a second line\n'), (None, None)])

    async def test_updates_stream(self) -> None:
        _log = await self.makeLog('s')

        _log.addStdout('out1\n')  # type: ignore[attr-defined]
        _log.addStdout('out2 ')  # type: ignore[attr-defined]
        _log.addStderr('err2\n')  # type: ignore[attr-defined]
        _log.addStdout('out3\n')  # type: ignore[attr-defined]
        _log.addStderr('err3')  # type: ignore[attr-defined]  # unfinished
        await _log.finish()

        log_data = await self.master.data.get(('logs', _log.logid))
        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))

        self.assertEqual(
            log_data,
            {
                'complete': True,
                'logid': 1,
                'name': 'testlog',
                'num_lines': 4,
                'slug': 'testlog',
                'stepid': 27,
                'type': 's',
            },
        )
        self.assertEqual(log_content['content'], 'oout1\neerr2\noout2 out3\neerr3\n')

    async def test_updates_flush(self) -> None:
        _log = await self.makeLog('s')

        _log.addStdout('out1\n')  # type: ignore[attr-defined]
        _log.addStdout('out2 ')  # type: ignore[attr-defined]
        _log.addStderr('err2\n')  # type: ignore[attr-defined]
        _log.addStdout('out3')  # type: ignore[attr-defined]
        _log.addStderr('err3')  # type: ignore[attr-defined]  # unfinished
        await _log.flush()

        log_data = await self.master.data.get(('logs', _log.logid))
        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))

        self.assertEqual(
            log_data,
            {
                'complete': False,
                'logid': 1,
                'name': 'testlog',
                'num_lines': 4,
                'slug': 'testlog',
                'stepid': 27,
                'type': 's',
            },
        )
        self.assertEqual(log_content['content'], 'oout1\neerr2\noout2 out3\neerr3\n')

    async def test_cleanup_text_stream_split_secret(self) -> None:
        _log = cast(
            "StreamLog",
            await self.makeLog('s', cleanup_text=lambda text: text.replace('s3cr3t', '<name>')),
        )
        delivered: list[tuple[str, str]] = []
        _log.subscribe(lambda stream, lines: delivered.append((stream, lines)))

        await _log.addHeader('cmd s3')
        await _log.addHeader('cr3t\n')
        await _log.addStdout('out s3c')
        await _log.addStdout('r3t\nmore s3')
        await _log.addStderr('err s3cr')
        await _log.addStdout('cr3t')  # unfinished
        await _log.addStderr('3t\n')
        await _log.finish()

        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))
        self.assertEqual(
            log_content['content'],
            'hcmd <name>\noout <name>\neerr <name>\nomore <name>\n',
        )
        self.assertNotIn('s3cr3t', repr(delivered))

    async def test_cleanup_text_plain_split_secret(self) -> None:
        _log = cast(
            "PlainLog",
            await self.makeLog('t', cleanup_text=lambda text: text.replace('s3cr3t', '<name>')),
        )

        await _log.addContent('a s3c')
        await _log.addContent('r3t\nb s3cr')
        await _log.addContent('3t')  # unfinished
        await _log.finish()

        log_content = await self.master.data.get(('logs', _log.logid, 'contents'))
        self.assertEqual(log_content['content'], 'a <name>\nb <name>\n')

    async def test_cleanup_text_secret_ending_with_newline(self) -> None:
        def cleanup(text: str) -> str:
            return text.replace('s3cr3t\n', '<name>')

        stream_log = cast("StreamLog", await self.makeLog('s', cleanup_text=cleanup))
        await stream_log.addStdout('s3cr3t\n')
        await stream_log.finish()
        plain_log = cast("PlainLog", await self.makeLog('t', cleanup_text=cleanup))
        await plain_log.addContent('s3cr3t\n')
        await plain_log.finish()

        stream_content = await self.master.data.get(('logs', stream_log.logid, 'contents'))
        self.assertEqual(stream_content['content'], 'o<name>\n')
        plain_content = await self.master.data.get(('logs', plain_log.logid, 'contents'))
        self.assertEqual(plain_content['content'], '<name>\n')

    async def test_unyielded_finish(self) -> None:
        _log = await self.makeLog('s')
        await _log.finish()
        with self.assertRaises(AssertionError):
            await _log.finish()


class InterfaceTests(interfaces.InterfaceTests):
    # for compatibility between old-style and new-style steps, both
    # buildbot.status.logfile.LogFile and buildbot.process.log.StreamLog must
    # meet this interface, at least until support for old-style steps is
    # removed.

    # ILogFile

    def test_signature_addStdout(self) -> None:
        @self.assertArgSpecMatches(self.log.addStdout)  # type: ignore[attr-defined]
        def addStdout(self: object, text: str | bytes) -> None:
            pass

    def test_signature_addStderr(self) -> None:
        @self.assertArgSpecMatches(self.log.addStderr)  # type: ignore[attr-defined]
        def addStderr(self: object, text: str | bytes) -> None:
            pass

    def test_signature_addHeader(self) -> None:
        @self.assertArgSpecMatches(self.log.addHeader)  # type: ignore[attr-defined]
        def addHeader(self: object, text: str | bytes) -> None:
            pass

    def test_signature_finish(self) -> None:
        @self.assertArgSpecMatches(self.log.finish)  # type: ignore[attr-defined]
        def finish(self: object) -> None:
            pass

    def test_signature_getName(self) -> None:
        @self.assertArgSpecMatches(self.log.getName)  # type: ignore[attr-defined]
        def getName(self: object) -> None:
            pass

    def test_getName(self) -> None:
        self.assertEqual(self.log.getName(), 'stdio')  # type: ignore[attr-defined]

    def test_signature_subscribe(self) -> None:
        @self.assertArgSpecMatches(self.log.subscribe)  # type: ignore[attr-defined]
        def subscribe(self: object, callback: Callable[..., Any]) -> None:
            pass

    def test_signature_unsubscribe(self) -> None:
        # method has been removed
        self.assertFalse(hasattr(self.log, 'unsubscribe'))  # type: ignore[attr-defined]

    def test_signature_getStep_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'getStep'))  # type: ignore[attr-defined]

    def test_signature_subscribeConsumer_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'subscribeConsumer'))  # type: ignore[attr-defined]

    def test_signature_hasContents_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'hasContents'))  # type: ignore[attr-defined]

    def test_signature_getText_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'getText'))  # type: ignore[attr-defined]

    def test_signature_readlines_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'readlines'))  # type: ignore[attr-defined]

    def test_signature_getTextWithHeaders_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'getTextWithHeaders'))  # type: ignore[attr-defined]

    def test_signature_getChunks_removed(self) -> None:
        self.assertFalse(hasattr(self.log, 'getChunks'))  # type: ignore[attr-defined]


class TestProcessItfc(InterfaceTests, unittest.TestCase):
    def setUp(self) -> None:
        self.log = log.StreamLog(mock.Mock(name='master'), 'stdio', 's', 101, str)


class TestFakeLogFile(InterfaceTests, unittest.TestCase):
    def setUp(self) -> None:
        self.log = fakelogfile.FakeLogFile('stdio')


class TestErrorRaised(unittest.TestCase):
    def instrumentTestedLoggerForError(
        self, testedLog: StreamLog | PlainLog
    ) -> StreamLog | PlainLog:
        def addRawLines(msg: str) -> defer.Deferred[None]:
            d: defer.Deferred[None] = defer.Deferred()

            def raiseError(_: None) -> None:
                d.errback(RuntimeError('DB has gone away'))

            reactor.callLater(10 ** (-6), raiseError, None)  # type: ignore[attr-defined]
            return d

        self.patch(testedLog, 'addRawLines', addRawLines)
        return testedLog

    async def testErrorOnStreamLog(self) -> None:
        tested_log = self.instrumentTestedLoggerForError(
            log.StreamLog(mock.Mock(name='master'), 'stdio', 's', 101, str)
        )

        correct_error_raised = False
        try:
            await tested_log.addStdout('msg\n')  # type: ignore[union-attr]
        except Exception as e:
            correct_error_raised = 'DB has gone away' in str(e)
        self.assertTrue(correct_error_raised)

    async def testErrorOnPlainLog(self) -> None:
        tested_log = self.instrumentTestedLoggerForError(
            log.PlainLog(mock.Mock(name='master'), 'stdio', 's', 101, str)
        )
        correct_error_raised = False
        try:
            await tested_log.addContent('msg\n')  # type: ignore[union-attr]
        except Exception as e:
            correct_error_raised = 'DB has gone away' in str(e)
        self.assertTrue(correct_error_raised)

    async def testErrorOnPlainLogFlush(self) -> None:
        tested_log = self.instrumentTestedLoggerForError(
            log.PlainLog(mock.Mock(name='master'), 'stdio', 's', 101, str)
        )
        correct_error_raised = False
        try:
            await tested_log.addContent('msg')  # type: ignore[union-attr]
            await tested_log.finish()
        except Exception as e:
            correct_error_raised = 'DB has gone away' in str(e)
        self.assertTrue(correct_error_raised)
