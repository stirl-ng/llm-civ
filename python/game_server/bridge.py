"""TCP link to the Civ V DLL (protocol v2, docs/protocol-v2.md).

The DLL is the client. It opens one connection, sends `hello`, and then pushes
events and answers commands, one JSON object per line.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 2
DEFAULT_PORT = 8770
# The DLL sends hello from the main thread, which can be busy with the other civilizations' turns.
HELLO_TIMEOUT = 120.0
REQUEST_TIMEOUT = 10.0
# The largest message is get_visible_tiles, about 250 bytes for each revealed tile.
MAX_LINE = 64 * 1024 * 1024

Message = dict[str, Any]


class BridgeError(Exception):
    """The game is not connected, or it did not answer."""


class Bridge:
    """Accepts the DLL's connection, matches replies to requests, forwards events.

    `on_message` runs inside the read loop for every message, in wire order and
    before the matching request resumes. State that depends on the order of a
    reply and an event must be updated there.
    """

    def __init__(
        self,
        on_message: Callable[[Message], None],
        on_disconnect: Callable[[], None],
        log: Callable[[str, Message], None] = lambda direction, message: None,
    ):
        self._on_message = on_message
        self._on_disconnect = on_disconnect
        self._log = log
        self._writer: Optional[asyncio.StreamWriter] = None
        self._pending: dict[str, asyncio.Future[Message]] = {}
        self._ids = itertools.count(1)
        self._server: Optional[asyncio.Server] = None
        self.last_heard: Optional[float] = None

    @property
    def connected(self) -> bool:
        return self._writer is not None

    @property
    def port(self) -> int:
        assert self._server is not None
        return self._server.sockets[0].getsockname()[1]

    async def start(self, host: str = "127.0.0.1", port: int = DEFAULT_PORT) -> None:
        self._server = await asyncio.start_server(self._serve, host, port, limit=MAX_LINE)
        logger.info("Waiting for the game on %s:%s", host, self.port)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
        self._drop()

    async def request(self, message: Message, timeout: float = REQUEST_TIMEOUT) -> Message:
        """Send a command and return the DLL's reply to it."""
        writer = self._writer
        if writer is None:
            raise BridgeError("The game is not connected.")
        request_id = str(next(self._ids))
        message = {**message, "request_id": request_id}
        future: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            self._log("outgoing", message)
            writer.write(json.dumps(message).encode() + b"\n")
            await writer.drain()
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            silent = time.monotonic() - (self.last_heard or 0)
            raise BridgeError(
                f"The game did not answer {message['type']} within {timeout:.0f}s "
                f"(last heard from it {silent:.0f}s ago)."
            ) from None
        except ConnectionError as e:
            raise BridgeError(f"The game disconnected: {e}") from e
        finally:
            self._pending.pop(request_id, None)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hello = await self._handshake(reader, writer)
            if hello is None:
                return
            # One game has one DLL. A new connection means the old one is dead,
            # even if TCP has not noticed yet.
            self._drop()
            self._writer = writer
            self._receive(hello)
            while line := await reader.readline():
                if self._writer is not writer:
                    return
                if message := _parse(line):
                    self._receive(message)
        except (ConnectionError, ValueError) as e:
            logger.warning("Game connection failed: %s", e)
        finally:
            if self._writer is writer:
                self._drop()
            writer.close()

    async def _handshake(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> Optional[Message]:
        try:
            hello = _parse(await asyncio.wait_for(reader.readline(), HELLO_TIMEOUT))
        except asyncio.TimeoutError:
            hello = None
        if not hello or hello.get("type") != "hello":
            logger.warning("Rejected a connection that did not start with hello")
            return None
        if hello.get("protocol") != PROTOCOL_VERSION:
            logger.error(
                "The DLL speaks protocol %s and this server speaks %s. Rebuild the older one.",
                hello.get("protocol"), PROTOCOL_VERSION,
            )
            error = {"type": "error", "code": "PROTOCOL_MISMATCH", "protocol": PROTOCOL_VERSION}
            writer.write(json.dumps(error).encode() + b"\n")
            await writer.drain()
            return None
        writer.write(json.dumps({"type": "hello_ack", "protocol": PROTOCOL_VERSION}).encode() + b"\n")
        await writer.drain()
        logger.info("Game connected: game_id=%s turn=%s", hello.get("game_id"), hello.get("turn"))
        return hello

    def _receive(self, message: Message) -> None:
        self.last_heard = time.monotonic()
        if message.get("type") != "heartbeat":
            self._log("incoming", message)
        try:
            self._on_message(message)
        except Exception:
            # One malformed event must not end the connection.
            logger.exception("Could not process %s", message.get("type"))
        future = self._pending.get(str(message.get("request_id")))
        if future and not future.done():
            future.set_result(message)

    def _drop(self) -> None:
        writer, self._writer = self._writer, None
        if writer is None:
            return
        writer.close()
        for future in self._pending.values():
            if not future.done():
                future.set_exception(BridgeError("The game disconnected."))
        self._on_disconnect()
        logger.info("Game disconnected")


def _parse(line: bytes) -> Optional[Message]:
    if not line.strip():
        return None
    try:
        message = json.loads(line.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as e:
        logger.warning("Dropped a message that is not JSON (%s): %.200r", e, line)
        return None
    return message if isinstance(message, dict) else None
