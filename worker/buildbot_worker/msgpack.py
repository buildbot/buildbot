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
from typing import TYPE_CHECKING
from typing import Any
from typing import Callable
from typing import MutableMapping

import msgpack
from autobahn.twisted.websocket import WebSocketClientFactory
from autobahn.twisted.websocket import WebSocketClientProtocol
from autobahn.websocket.types import ConnectingRequest
from twisted.internet import defer
from twisted.python import log

from buildbot_worker.base import ProtocolCommandBase
from buildbot_worker.util import deferwaiter
from buildbot_worker.util.twisted import any_to_async
from buildbot_worker.util.twisted import async_to_deferred

if TYPE_CHECKING:
    from autobahn.wamp.types import TransportDetails
    from autobahn.websocket.types import ConnectionResponse
    from twisted.internet.defer import Deferred
    from twisted.python.failure import Failure
    from twisted.spread.pb import RemoteReference

    from buildbot_worker.base import BotBase


class RemoteWorkerError(Exception):
    pass


def decode_http_authorization_header(value: str) -> tuple[str, str]:
    if value[:5] != 'Basic':
        raise ValueError("Value should always start with 'Basic'")

    credentials_str = base64.b64decode(value[6:]).decode()
    if ':' not in credentials_str:
        raise ValueError("String of credentials should always have a colon.")

    username, password = credentials_str.split(':', maxsplit=1)
    return (username, password)


def encode_http_authorization_header(name: bytes, password: bytes) -> str:
    if b":" in name:
        raise ValueError("Username is not allowed to contain a colon.")
    userpass = name + b':' + password
    return 'Basic ' + base64.b64encode(userpass).decode()


class ProtocolCommandMsgpack(ProtocolCommandBase):
    def __init__(
        self,
        unicode_encoding: str,
        worker_basedir: str,
        buffer_size: int,
        buffer_timeout: int,
        max_line_length: int,
        newline_re: str,
        builder_is_running: int,
        on_command_complete: Callable[[], None],
        protocol: BuildbotWebSocketClientProtocol,
        command_id: str,
        command: str,
        args: dict[str, list[str] | str],
    ) -> None:
        ProtocolCommandBase.__init__(
            self,
            unicode_encoding,
            worker_basedir,
            buffer_size,
            buffer_timeout,
            max_line_length,
            newline_re,
            builder_is_running,
            on_command_complete,
            None,
            command,
            command_id,
            args,
        )
        self.protocol = protocol

    def protocol_args_setup(self, command: str, args: dict[str, Any]) -> None:
        if "want_stdout" in args:
            if args["want_stdout"]:
                args["want_stdout"] = 1
            else:
                args["want_stdout"] = 0

        if "want_stderr" in args:
            if args["want_stderr"]:
                args["want_stderr"] = 1
            else:
                args["want_stderr"] = 0

        # to silence the ValueError in class Command() init
        if (command in ("upload_directory", "upload_file")) and 'writer' not in args:
            args['writer'] = None
        if command == "download_file" and 'reader' not in args:
            args['reader'] = None

    def protocol_send_update_message(self, message: list[tuple[str, Any]]) -> None:
        d: Deferred[Any] = self.protocol.get_message_result({
            'op': 'update',
            'args': message,
            'command_id': self.command_id,
        })
        d.addErrback(self._ack_failed, "ProtocolCommandBase.send_update")

    def protocol_notify_on_disconnect(self) -> None:
        pass

    @async_to_deferred
    async def protocol_complete(self, failure: Failure | None) -> None:
        self.flush_command_output()
        if failure is not None:
            failure = str(failure)  # type: ignore[assignment]
        await self.protocol.get_message_result({
            'op': 'complete',
            'args': failure,
            'command_id': self.command_id,
        })

    def protocol_update_upload_file_close(self, writer: RemoteReference) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_upload_file_close',
            'command_id': self.command_id,
        })

    def protocol_update_upload_file_utime(
        self,
        writer: RemoteReference,
        access_time: float,
        modified_time: float,
    ) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_upload_file_utime',
            'access_time': access_time,
            'modified_time': modified_time,
            'command_id': self.command_id,
        })

    def protocol_update_upload_file_write(
        self,
        writer: RemoteReference,
        data: str | bytes,
    ) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_upload_file_write',
            'args': data,
            'command_id': self.command_id,
        })

    def protocol_update_upload_directory(self, writer: RemoteReference) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_upload_directory_unpack',
            'command_id': self.command_id,
        })

    def protocol_update_upload_directory_write(
        self,
        writer: RemoteReference,
        data: str | bytes,
    ) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_upload_directory_write',
            'args': data,
            'command_id': self.command_id,
        })

    def protocol_update_read_file_close(self, reader: RemoteReference) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_read_file_close',
            'command_id': self.command_id,
        })

    def protocol_update_read_file(self, reader: RemoteReference, length: int) -> Deferred:
        return self.protocol.get_message_result({
            'op': 'update_read_file',
            'length': length,
            'command_id': self.command_id,
        })


class ConnectionLostError(Exception):
    pass


class BuildbotWebSocketClientProtocol(WebSocketClientProtocol):
    debug = False
    factory: BuildbotWebSocketClientFactory

    MessageType = MutableMapping[str, Any]

    def __init__(self) -> None:
        super().__init__()
        self.seq_num_to_waiters_map: dict[int, Deferred[Any]] = {}
        self._deferwaiter = deferwaiter.DeferWaiter()

    def onConnect(self, response: ConnectionResponse) -> None:
        if self.debug:
            log.msg(f"Server connected: {response.peer}")

    def onConnecting(self, transport_details: TransportDetails) -> ConnectingRequest:
        if self.debug:
            log.msg(f"Connecting; transport details: {transport_details}")

        auth_header = encode_http_authorization_header(self.factory.name, self.factory.password)

        return ConnectingRequest(
            host=self.factory.host,
            port=self.factory.port,
            resource=self.factory.resource,
            headers={"Authorization": auth_header},
            useragent=self.factory.useragent,
            origin=self.factory.origin,
            protocols=self.factory.protocols,
        )

    def maybe_log_worker_to_master_msg(self, message: MessageType) -> None:
        if self.debug:
            log.msg("WORKER -> MASTER message: ", message)

    def maybe_log_master_to_worker_msg(self, message: MessageType) -> None:
        if self.debug:
            log.msg("MASTER -> WORKER message: ", message)

    def contains_msg_key(self, msg: MessageType, keys: tuple[str, ...]) -> None:
        for k in keys:
            if k not in msg:
                raise KeyError(f'message did not contain obligatory "{k}" key')

    def onOpen(self) -> None:
        if self.debug:
            log.msg("WebSocket connection open.")
        self.seq_number = 0

    def call_print(self, msg: MessageType) -> None:
        is_exception = False
        try:
            self.contains_msg_key(msg, ('message',))
            self.factory.buildbot_bot.remote_print(msg['message'])
            result = None
        except Exception as e:
            is_exception = True
            result = str(e)

        self.send_response_msg(msg, result, is_exception)

    def call_keepalive(self, msg: MessageType) -> None:
        result = None
        is_exception = False
        try:
            if self.debug:
                log.msg("Connection keepalive confirmed.")
        except Exception:
            pass

        self.send_response_msg(msg, result, is_exception)

    @async_to_deferred
    async def call_get_worker_info(self, msg: MessageType) -> None:
        try:
            result = await any_to_async(self.factory.buildbot_bot.remote_getWorkerInfo())
            self.send_response_msg(msg, result, is_exception=False)
        except Exception as e:
            self.send_response_msg(msg, str(e), is_exception=True)

    def call_set_worker_settings(self, msg: MessageType) -> None:
        is_exception = False
        try:
            self.contains_msg_key(msg, ('args',))
            for setting in ["buffer_size", "buffer_timeout", "newline_re", "max_line_length"]:
                if setting not in msg["args"]:
                    raise KeyError('message did not contain obligatory settings for worker')

            self.factory.buildbot_bot.buffer_size = msg["args"]["buffer_size"]
            self.factory.buildbot_bot.buffer_timeout = msg["args"]["buffer_timeout"]
            self.factory.buildbot_bot.newline_re = msg["args"]["newline_re"]
            self.factory.buildbot_bot.max_line_length = msg["args"]["max_line_length"]
            result = None
        except Exception as e:
            is_exception = True
            result = str(e)

        self.send_response_msg(msg, result, is_exception)

    @async_to_deferred
    async def call_start_command(self, msg: MessageType) -> None:
        is_exception = False
        try:
            self.contains_msg_key(msg, ('command_id', 'command_name', 'args'))
            # send an instance, on which get_message_result will be called
            await any_to_async(
                self.factory.buildbot_bot.start_command(  # type: ignore[attr-defined]
                    self, msg['command_id'], msg['command_name'], msg['args']
                )
            )
            result = None
        except Exception as e:
            is_exception = True
            result = str(e)

        self.send_response_msg(msg, result, is_exception)

    @async_to_deferred
    async def call_shutdown(self, msg: MessageType) -> None:
        is_exception = False
        try:
            await any_to_async(self.factory.buildbot_bot.remote_shutdown())  # type: ignore[func-returns-value]
            result = None
        except Exception as e:
            is_exception = True
            result = str(e)

        self.send_response_msg(msg, result, is_exception)

    @async_to_deferred
    async def call_interrupt_command(self, msg: MessageType) -> None:
        is_exception = False
        try:
            self.contains_msg_key(msg, ('command_id', 'why'))
            # send an instance, on which get_message_result will be called
            await any_to_async(
                self.factory.buildbot_bot.interrupt_command(  # type: ignore[attr-defined]
                    msg['command_id'],
                    msg['why'],
                )
            )
            result = None
        except Exception as e:
            is_exception = True
            result = str(e)
        self.send_response_msg(msg, result, is_exception)

    def _response_handler(self, msg: MessageType) -> None:
        # stop waiting for a response of this command
        waiter = self.seq_num_to_waiters_map.pop(msg['seq_number'])
        if "is_exception" in msg:
            waiter.errback(RemoteWorkerError(msg['result']))
        else:
            waiter.callback(msg['result'])

    def send_response_msg(
        self,
        msg: MessageType,
        result: str | dict[str, str] | None,
        is_exception: bool,
    ) -> None:
        dict_output = {'op': 'response', 'seq_number': msg['seq_number'], 'result': result}

        if is_exception:
            dict_output['is_exception'] = True
        self.maybe_log_worker_to_master_msg(dict_output)
        payload = msgpack.packb(dict_output)
        self.sendMessage(payload, isBinary=True)

    def onMessage(self, payload: bytes, isBinary: bool) -> None:
        if not isBinary:
            log.msg('Message type form master unsupported')
            return

        msg = msgpack.unpackb(payload, raw=False)
        self.maybe_log_master_to_worker_msg(msg)

        if 'seq_number' not in msg or 'op' not in msg:
            log.msg(f'Invalid message from master: {msg}')
            return

        message_handlers: dict[
            str,
            Callable[[BuildbotWebSocketClientProtocol.MessageType], Deferred[None] | None],
        ] = {
            "print": self.call_print,
            "keepalive": self.call_keepalive,
            "set_worker_settings": self.call_set_worker_settings,
            "get_worker_info": self.call_get_worker_info,
            "start_command": self.call_start_command,
            "shutdown": self.call_shutdown,
            "interrupt_command": self.call_interrupt_command,
            "response": self._response_handler,
        }
        handler = message_handlers.get(msg['op'])
        if handler is not None:
            self._deferwaiter.add(handler(msg))
        else:
            self.send_response_msg(
                msg,
                "Command {} does not exist.".format(msg['op']),
                is_exception=True,
            )

    @async_to_deferred
    async def get_message_result(self, msg: MessageType) -> Any:
        msg['seq_number'] = self.seq_number
        self.maybe_log_worker_to_master_msg(msg)
        msg = msgpack.packb(msg)
        d: defer.Deferred[Any] = defer.Deferred()
        self.seq_num_to_waiters_map[self.seq_number] = d
        self.seq_number = self.seq_number + 1
        self.sendMessage(msg, isBinary=True)
        return await d

    def onClose(self, wasClean: bool, code: int, reason: str) -> None:
        if self.debug:
            log.msg(f"WebSocket connection closed: {reason}")
        # stop waiting for the responses of all commands
        for seq_number in self.seq_num_to_waiters_map:
            self.seq_num_to_waiters_map[seq_number].errback(ConnectionLostError("Connection lost"))
        self.seq_num_to_waiters_map.clear()


class BuildbotWebSocketClientFactory(WebSocketClientFactory):
    protocol: type[BuildbotWebSocketClientProtocol] = BuildbotWebSocketClientProtocol

    def __init__(
        self,
        *args: Any,
        buildbot_bot: BotBase,
        name: bytes,
        password: bytes,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)

        self.buildbot_bot = buildbot_bot
        self.name = name
        self.password = password

    def waitForCompleteShutdown(self) -> None:
        pass
