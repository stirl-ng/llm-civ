"""Transports that connect the test harness to the DLL.

The tests use only the DllTransport interface. TcpTransport listens where the
Game Server would, with the Game Server's own bridge (docs/protocol-v2.md).
"""

from __future__ import annotations

import asyncio
import queue
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Iterable, Optional

from game_server.bridge import DEFAULT_PORT, Bridge, BridgeError
from game_server.game_log import GameLog

LOG_DIR = Path(__file__).resolve().parent.parent / "logs" / "dlltest"

# Pushed into the event queue when the DLL goes away, so a waiting test
# fails at once instead of at its timeout.
_DISCONNECTED = "_disconnected"


class TransportError(Exception):
    """The DLL did not answer, went away, or could not be reached."""


class DllTransport(ABC):
    """Request/response plus pushed events, independent of the wire."""

    @abstractmethod
    def start(self) -> None:
        """Start listening for the DLL."""

    @abstractmethod
    def wait_connected(self, timeout: float) -> None:
        """Block until the DLL connects. Raise TransportError on timeout."""

    @abstractmethod
    def request(self, message: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
        """Send a command and return the DLL's response to it."""

    @abstractmethod
    def next_event(
        self, types: Optional[Iterable[str]] = None, timeout: float = 10.0
    ) -> dict[str, Any]:
        """Return the next pushed event, skipping types not in `types`."""

    @abstractmethod
    def stop(self) -> None:
        """Close the connection."""


class TcpTransport(DllTransport):
    """Runs the bridge on its own event loop, because the tests are synchronous."""

    def __init__(self, port: int = DEFAULT_PORT, log_dir: Path = LOG_DIR):
        self._port = port
        self._events: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._connected = threading.Event()
        self._game_id: Optional[int] = None
        # A separate folder keeps test traffic out of real game logs.
        log = GameLog(lambda: self._game_id, log_dir)
        self._bridge = Bridge(self._on_message, self._on_disconnect, log.write)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="dlltest-tcp", daemon=True)

    @property
    def port(self) -> int:
        return self._bridge.port

    def start(self) -> None:
        self._thread.start()
        try:
            self._run(self._bridge.start(port=self._port), 5)
        except OSError as e:
            raise TransportError(
                f"Cannot listen on port {self._port} ({e}). Stop the Game Server before running the DLL tests."
            ) from e

    def wait_connected(self, timeout: float) -> None:
        if not self._connected.wait(timeout):
            raise TransportError(
                f"The DLL did not connect within {timeout:.0f}s. In Civ V, go to Mods > Next > "
                "Load Game and load a dlltest_* save (see python/dlltest/saves.yaml)."
            )

    def request(self, message: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
        try:
            return self._run(self._bridge.request(dict(message), timeout), timeout + 5)
        except BridgeError as e:
            raise TransportError(f"{message.get('type')}: {e}") from e

    def next_event(
        self, types: Optional[Iterable[str]] = None, timeout: float = 10.0
    ) -> dict[str, Any]:
        wanted = set(types) if types is not None else None
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TransportError(f"No {sorted(wanted) if wanted else 'event'} within {timeout:.0f}s")
            try:
                event = self._events.get(timeout=remaining)
            except queue.Empty:
                continue
            if event.get("type") == _DISCONNECTED:
                raise TransportError("DLL disconnected")
            if wanted is None or event.get("type") in wanted:
                return event

    def stop(self) -> None:
        self._run(self._bridge.stop(), 5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)

    def _run(self, coroutine: Any, timeout: float) -> Any:
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout)

    # --- Called on the bridge's loop ---

    def _on_message(self, message: dict[str, Any]) -> None:
        self._game_id = message.get("game_id", self._game_id)
        # The bridge gives replies to the caller. Only pushed messages are events.
        if "request_id" not in message:
            self._events.put(message)
        self._connected.set()

    def _on_disconnect(self) -> None:
        self._connected.clear()
        self._events.put({"type": _DISCONNECTED})
