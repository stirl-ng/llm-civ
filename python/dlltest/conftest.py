"""Session fixtures: connect to the DLL once and check the right save is loaded."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import pytest
import yaml

from dlltest.schema import SchemaBook
from dlltest.transport import DllTransport, TcpTransport, TransportError

SAVES_FILE = Path(__file__).resolve().parent / "saves.yaml"

# hello is the first message of every connection, and it carries the game's identity.
_IDENTITY_EVENTS = ("hello",)


@dataclass(frozen=True)
class Game:
    save: str
    game_id: int
    player_id: int
    turn: int
    info: dict[str, Any]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--connect-timeout", type=float, default=30.0,
        help="Seconds to wait for the DLL to connect (default 30).",
    )
    parser.addoption(
        "--soak-turns", type=int, default=0,
        help="Turns for test_soak to end (default 0: skip the soak).",
    )
    parser.addoption(
        "--any-game", action="store_true",
        help="Accept a game that is not a known test save. Only for test_coordinates.py and test_leaders.py.",
    )
    parser.addoption(
        "--update-schemas", action="store_true",
        help="Merge every message seen into schemas/<type>.json instead of checking against it.",
    )
    parser.addoption(
        "--update-snapshots", action="store_true",
        help="Rewrite snapshots/<save>/*.json from this run instead of comparing.",
    )


class CheckedTransport(DllTransport):
    """Wraps a transport and checks every reply and event against its schema."""

    def __init__(self, inner: DllTransport, schemas: SchemaBook):
        self._inner = inner
        self._schemas = schemas

    def start(self) -> None:
        self._inner.start()

    def wait_connected(self, timeout: float) -> None:
        self._inner.wait_connected(timeout)

    def request(self, message: dict[str, Any], timeout: float = 10.0) -> dict[str, Any]:
        response = self._inner.request(message, timeout)
        self._schemas.check(response)
        return response

    def next_event(self, types: Optional[Iterable[str]] = None, timeout: float = 10.0) -> dict[str, Any]:
        event = self._inner.next_event(types, timeout)
        self._schemas.check(event)
        return event

    def stop(self) -> None:
        self._inner.stop()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "smoke: fast per-command checks against a loaded test save")
    config.addinivalue_line("markers", "snapshot: compare read responses with stored copies")
    config.addinivalue_line("markers", "soak: end many turns and watch for crashes or hangs")


# Run order. Reads go before writes so they see the save as loaded; turn tests
# go last because they end the turn. test_coverage needs no game, so it runs first.
_MODULE_ORDER = ["test_coverage", "test_snapshots", "test_commands", "test_writes", "test_coordinates", "test_leaders", "test_turns"]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    def rank(item: pytest.Item) -> int:
        name = item.module.__name__.rsplit(".", 1)[-1]
        return _MODULE_ORDER.index(name) if name in _MODULE_ORDER else len(_MODULE_ORDER)

    items.sort(key=rank)  # stable: keeps file order within a module


def _wait_for_turn(transport: DllTransport, turn: int) -> int:
    """Wait for the DLL to push the start of `turn`.

    An autosave made at the end of a turn finishes that turn only after the DLL
    connects, so its first hello still carries the turn before.
    """
    while True:
        try:
            event = transport.next_event(types=("turn_start",), timeout=60)
        except TransportError as e:
            pytest.exit(f"The loaded save did not reach its turn {turn}: {e}", returncode=3)
        if event["turn"] >= turn:
            return event["turn"]


def _identify(transport: DllTransport, any_game: bool) -> Game:
    try:
        event = transport.next_event(types=_IDENTITY_EVENTS, timeout=12)
    except TransportError as e:
        pytest.exit(f"Could not identify the loaded game: {e}", returncode=3)

    game_id, turn = event.get("game_id"), event.get("turn")
    saves: dict[str, dict[str, Any]] = yaml.safe_load(SAVES_FILE.read_text())["saves"]
    for name, info in saves.items():
        if info["game_id"] == game_id:
            # A game that has moved past the save's turn is still this save: the
            # turn and soak tests run on it, and fresh_save skips the tests that
            # need the save exactly as loaded.
            if turn < info["turn"]:
                turn = _wait_for_turn(transport, info["turn"])
            return Game(name, game_id, event.get("player_id"), turn, info)

    if any_game:
        return Game("unknown", game_id, event.get("player_id"), turn, {"turn": turn})
    known = ", ".join(f"'dlltest_{name}'" for name in saves)
    pytest.exit(
        f"The loaded game (game_id {game_id}, turn {turn}) is not a known test save. "
        f"Load one of {known} from Mods > Next > Load Game (install them with "
        f"scripts/install-test-saves.ps1). For a new save, add it to {SAVES_FILE.name}.",
        returncode=3,
    )


@pytest.fixture(scope="session")
def schemas(pytestconfig: pytest.Config):
    book = SchemaBook(update=pytestconfig.getoption("--update-schemas"))
    yield book
    if book.update:
        written = book.save()
        print(f"\nupdated {len(written)} schemas in python/dlltest/schemas/: {', '.join(written)}")


@pytest.fixture(scope="session")
def _connection(pytestconfig: pytest.Config, schemas: SchemaBook):
    transport = CheckedTransport(TcpTransport(), schemas)
    try:
        transport.start()
        transport.wait_connected(pytestconfig.getoption("--connect-timeout"))
    except TransportError as e:
        transport.stop()
        pytest.exit(str(e), returncode=3)
    game = _identify(transport, pytestconfig.getoption("--any-game"))
    yield transport, game
    transport.stop()


@pytest.fixture(scope="session")
def dll(_connection) -> DllTransport:
    return _connection[0]


@pytest.fixture(scope="session")
def game(_connection) -> Game:
    return _connection[1]


@pytest.fixture(scope="module")
def fresh_save(call, game: Game) -> None:
    """Skip unless the save is as loaded: its start turn, every unit awake with full moves."""
    if game.turn != game.info["turn"]:
        pytest.skip(
            f"the game is on turn {game.turn}, but 'dlltest_{game.save}' starts on turn "
            f"{game.info['turn']}; reload it to run these tests"
        )
    for unit in call("get_units", "units_result")["units"]:
        if unit["moves_remaining"] != unit["max_moves"] or unit["activity"] != "AWAKE":
            pytest.skip("the game changed since the save was loaded; reload it to run these tests")


@pytest.fixture(scope="session")
def call(dll: DllTransport) -> Callable[..., dict[str, Any]]:
    """Send a command and assert that the DLL answered with `result_type`."""

    def _call(msg_type: str, result_type: str, **args: Any) -> dict[str, Any]:
        response = dll.request({"type": msg_type, **args})
        assert response.get("type") != "error", f"{msg_type} returned an error: {response}"
        assert response.get("type") == result_type, (
            f"{msg_type}: expected type '{result_type}', got '{response.get('type')}'"
        )
        return response

    return _call
