"""End to end: a real MCP client, the Game Server, and a fake DLL over real TCP."""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager

import pytest
from mcp import Client

from game_server import views
from game_server.server import GameServer, build_mcp
from game_server.tests.fake_dll import GAME_ID, SNAPSHOTS, FakeDll


@asynccontextmanager
async def playing(tmp_path, **options):
    game = GameServer(log_dir=tmp_path, **options)
    await game.bridge.start(port=0)
    dll = FakeDll(game.bridge.port)
    async with Client(build_mcp(game)) as client:
        try:
            yield game, dll, client
        finally:
            await game.bridge.stop()


async def call(client: Client, tool: str, **args) -> tuple[bool, str]:
    result = await client.call_tool(tool, args)
    return not result.is_error, "\n".join(c.text for c in result.content)


async def settle() -> None:
    """Let messages in flight arrive."""
    await asyncio.sleep(0.2)


def run(coro) -> None:
    asyncio.run(asyncio.wait_for(coro, 20))


def notification(turn: int, text: str, player_id: int = 0) -> dict:
    return dict(type="notification", game_id=GAME_ID, player_id=player_id, turn=turn, summary=text, message=text)


def test_briefing_shows_what_a_player_sees(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await dll.push(**notification(12, "[COLOR_POSITIVE_TEXT]Barbarians[ENDCOLOR] sighted"))
            await settle()
            ok, text = await call(client, "get_briefing")
            assert ok, text
            for expected in (
                "# Turn 12 of 330 (3280 BC)\nScores: you 41. Not met yet: 5", "- [turn 12] Barbarians sighted", "Gold: 37 (+3 per turn)",
                "Happiness: +9", "Culture: 4/10 to next policy (+2 per turn)", "Golden age: 113/335",
                "Paris (city 1025) at (50,17) [capital], population 2, food 14/16 (grows in 1 turn), strength 16.3",
                "Producing: Granary, 5 turns left", "Warrior (unit 1002) at (49,17), moves 2/2",
                "Researching: Sailing, 1 turn left", "Need orders:\nWarrior (unit 1002)", "- 3 units above need orders",
            ):
                assert expected in text, f"{expected!r} not in:\n{text}"
    run(scenario())


def test_end_turn_returns_the_next_briefing(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            await settle()
            for turn in range(12, 15):
                ok, text = await call(client, "end_turn", turn=turn, code=game.turn_code(turn))
                assert ok and f"# Turn {turn + 1}" in text, text
    run(scenario())


def test_a_turn_cannot_end_before_the_agent_saw_it(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            _, text = await call(client, "get_briefing")
            code = re.search(r'code="(\w+)"', text).group(1)
            # One message from the agent with several calls: the first is right, the rest are guesses.
            ok, _ = await call(client, "end_turn", turn=12, code=code)
            assert ok
            for tool in ("end_turn", "force_end_turn"):
                ok, text = await call(client, tool, turn=13, code=code)
                assert not ok and "Turn 13 was not ended" in text, text
            assert dll.turn == 13
    run(scenario())


def test_calls_sent_together_run_in_order(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            await settle()
            # As in a real game: the move first looks the unit up, so the end of the turn overtook it.
            unit = json.loads((SNAPSHOTS / "get_units.json").read_text())["units"][0]
            for first, second in (("move", "end"), ("end", "move")):
                dll.received.clear()
                turn = dll.turn
                calls = {
                    "move": lambda: call(client, "move_unit", unit_id=unit["id"], x=unit["x"], y=unit["y"]),
                    "end": lambda: call(client, "end_turn", turn=turn, code=game.turn_code(turn)),
                }
                results = await asyncio.gather(calls[first](), calls[second]())
                assert all(ok for ok, _ in results), results
                sent = [m["type"] for m in dll.received]
                assert sent.index("move_unit") < sent.index("end_turn"), sent
    run(scenario())


def test_end_turn_waits_for_slow_ai_turns(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            dll.auto_next_turn = False
            await dll.connect()
            await settle()
            ending = asyncio.create_task(call(client, "end_turn", turn=12, code=game.turn_code(12)))
            await asyncio.sleep(0.3)
            assert not ending.done()
            await dll.push(**notification(12, "A Worker was killed"))
            await dll.start_turn(13)
            ok, text = await ending
            assert ok and "# Turn 13" in text and "- [turn 12] A Worker was killed" in text, text
    run(scenario())


def test_long_wait_hands_control_back_and_can_resume(tmp_path):
    async def scenario():
        async with playing(tmp_path, turn_wait=0.2) as (game, dll, client):
            dll.auto_next_turn = False
            await dll.connect()
            await settle()
            ok, text = await call(client, "end_turn", turn=12, code=game.turn_code(12))
            assert ok and "Call wait_for_turn" in text, text
            ok, text = await call(client, "get_briefing")
            assert not ok and "not your turn" in text
            await dll.start_turn(13)
            # A client that timed out may send the same end_turn again.
            ok, text = await call(client, "end_turn", turn=12, code=game.turn_code(12))
            assert ok and "# Turn 13" in text, text
            assert [m["type"] for m in dll.received].count("end_turn") == 1, "turn 13 must not be ended unseen"
    run(scenario())


def test_refused_end_turn_lists_the_blockers(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            dll.replies["end_turn"] = {"type": "error", "code": "CANNOT_END_TURN", "message": "Cannot end turn"}
            await dll.connect()
            await settle()
            ok, text = await call(client, "end_turn", turn=12, code=game.turn_code(12))
            assert not ok and "Scout (unit 1049) at (50,18) needs orders" in text, text
    run(scenario())


def test_end_of_turn_taken_back_by_the_game(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            dll.auto_next_turn = False
            await dll.connect()
            await settle()
            ending = asyncio.create_task(call(client, "end_turn", turn=12, code=game.turn_code(12)))
            await settle()
            await dll.push(type="turn_end_cancelled", game_id=GAME_ID, player_id=0, turn=12, reason="idle unit")
            ok, text = await ending
            assert not ok and "idle unit" in text, text
            ok, _ = await call(client, "get_briefing")
            assert ok, "it is still turn 12"
    run(scenario())


def test_heartbeat_does_not_move_the_turn(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, _):
            await dll.connect()
            await dll.push(type="heartbeat", game_id=GAME_ID, player_id=0, turn=99)
            await settle()
            assert game.player.active_turn == 12
    run(scenario())


def test_events_reach_the_agent_once_and_only_its_own(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await dll.push(**notification(12, "Yours"))
            await dll.push(**notification(12, "Secret", player_id=3))
            await dll.push(type="tech_researched", game_id=GAME_ID, player=3, tech=7, turn=12)
            await settle()
            _, first = await call(client, "order_unit", unit_id=1002, order="fortify")
            _, second = await call(client, "order_unit", unit_id=1049, order="skip")
            assert "Yours" in first and "Secret" not in first and "tech 7" not in first, first
            assert "Since your last call" not in second, second
            assert "Yours" in (await call(client, "get_events"))[1]
    run(scenario())


def test_refused_command_is_an_error_with_the_reason(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll.replies["unit_heal"] = {
                "type": "unit_heal_result", "success": False,
                "error": {"code": "CANNOT_HEAL", "message": "Unit is at full health"},
            }
            await dll.connect()
            await settle()
            ok, text = await call(client, "order_unit", unit_id=1002, order="heal")
            assert not ok and "CANNOT_HEAL: Unit is at full health" in text
    run(scenario())


def test_cannot_move_someone_elses_unit(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            ok, text = await call(client, "move_unit", unit_id=4242, x=1, y=1)
            assert not ok and "no unit 4242" in text
            assert "move_unit" not in [m["type"] for m in dll.received]
    run(scenario())


def test_reconnect_during_the_wait(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            dll.auto_next_turn = False
            await dll.connect()
            await settle()
            ending = asyncio.create_task(call(client, "end_turn", turn=12, code=game.turn_code(12)))
            await settle()
            await dll.close()
            # turn_start is lost while the link is down; hello says where the game is.
            dll.turn, dll.active = 13, True
            await dll.connect()
            ok, text = await ending
            assert ok and "# Turn 13" in text, text
    run(scenario())


def test_disconnect_fails_a_pending_command_at_once(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll.replies["get_units"] = lambda request: None
            await dll.connect()
            await settle()
            pending = asyncio.create_task(call(client, "get_units"))
            await settle()
            await dll.close()
            ok, text = await pending
            assert not ok and "disconnected" in text
    run(scenario())


def test_wrong_protocol_and_strangers_are_rejected(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, _):
            assert (await dll.connect(protocol=1))["code"] == "PROTOCOL_MISMATCH"
            reader, writer = await asyncio.open_connection("127.0.0.1", game.bridge.port)
            writer.write(b"POST / HTTP/1.1\r\n\r\n")
            assert await reader.read() == b""
            assert not game.bridge.connected
    run(scenario())


def test_large_replies_survive(tmp_path):
    """v1 dropped replies over 64 KB, which a map reaches at a few hundred tiles."""
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            tile = {"terrain_type": 1, "feature_type": -1, "plot_type": 2, "is_water": False,
                    "is_hills": False, "is_mountain": False, "is_visible": True}
            dll.replies["get_visible_tiles"] = {
                "type": "visible_tiles_result", "map_width": 128, "map_height": 80, "turn": 12,
                "tiles": [{**tile, "x": x, "y": y} for x in range(128) for y in range(80)],
            }
            await dll.connect()
            await settle()
            ok, text = await call(client, "get_map", x=50, y=17, radius=1)
            assert ok and text.count("distance 1:") == 6, text
    run(scenario())


def test_map_names_terrain_as_the_game_does(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            _, text = await call(client, "get_map", x=50, y=17, radius=6)
            for expected in (
                "(50,17) distance 0: Plains, hills, road, owned by France (player 0), 2 food+2 production | your city Paris",
                "(50,16) distance 1: Plains, Forest, Deer, owned by France (player 0), 2 food+1 production | your Worker (unit 1056)",
                "(48,16) distance 3: Desert, Flood Plains, river",
                "(50,19) distance 2: Grassland, Marsh, Sugar",
                "(51,16) distance 1: Coast, Fish, owned by France (player 0), 2 food",
            ):
                assert expected in text, f"{expected!r} not in:\n{text}"
    run(scenario())


def test_every_read_tool_renders_recorded_replies(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            for tool, args, expected in (
                ("get_turn_blockers", {}, "Warrior (unit 1002)"),
                ("get_empire", {}, "Gold: 37"),
                ("get_demographics", {}, "military: 13, rank 1 of 6"),
                ("get_research", {}, "Archery (tech 3, 5 turns)"),
                ("get_policies", {}, "Open branches: Liberty (branch 1)"),
                ("get_cities", {}, "Paris"),
                ("get_city_production", {"city_id": 1025}, "order_type unit:\n- Settler (item 0, 9 turns): 71 production, 2 moves"),
                ("get_units", {}, "Scout (unit 1049)"),
                ("get_reachable_tiles", {"unit_id": 1002}, "(50,17): 1 moves left on arrival"),
                ("get_build_options", {"unit_id": 1056}, "Construct a Farm (build_type 2, 5 turns, +1 food)"),
                ("get_promotions", {"unit_id": 1049}, "Has: Ignores Terrain Cost"),
            ):
                ok, text = await call(client, tool, **args)
                assert ok and expected in text, f"{tool}: {text}"
    run(scenario())


def test_log_keeps_the_exchange(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            await call(client, "get_empire")
    run(scenario())
    entries = [json.loads(line) for line in (tmp_path / f"game_{GAME_ID}.jsonl").read_text().splitlines()]
    assert [e["type"] for e in entries] == ["hello", "get_player_status", "player_status_result", "tool_call"]
    assert (entries[-1]["tool"], entries[-1]["ok"]) == ("get_empire", True) and entries[-1]["seconds"] >= 0


@pytest.mark.parametrize("a,b,width,expected", [
    ((50, 17), (50, 17), 0, 0), ((50, 17), (51, 18), 0, 1), ((50, 17), (50, 19), 0, 2),
    ((50, 17), (49, 18), 0, 2), ((0, 10), (65, 10), 66, 1), ((0, 10), (65, 10), 0, 65),
])
def test_hex_distance(a, b, width, expected):
    assert views.hex_distance(*a, *b, width) == expected


@pytest.mark.parametrize("wraps", [True, False])
@pytest.mark.parametrize("width,height", [(40, 24), (66, 42), (21, 10)])
def test_hex_distance_is_the_number_of_steps(width, height, wraps):
    """Against a walk over the grid, with the neighbors that Civ V's plotDirection gives (STI-10)."""
    start = (3, 5)
    steps, edge = {start: 0}, [start]
    while edge:
        x, y = edge.pop(0)
        right = x + (y & 1)
        for nx, ny in ((x + 1, y), (x - 1, y), (right, y + 1), (right - 1, y + 1), (right, y - 1), (right - 1, y - 1)):
            tile = (nx % width if wraps else nx, ny)
            if 0 <= tile[0] < width and 0 <= ny < height and tile not in steps:
                steps[tile] = steps[x, y] + 1
                edge.append(tile)
    assert len(steps) == width * height
    assert {t: views.hex_distance(*start, *t, width if wraps else 0) for t in steps} == steps


def test_map_with_edges_does_not_wrap(tmp_path):
    tiles = [
        dict(x=x, y=5, plot_type=2, terrain_type=0, feature_type=-1, is_hills=False, is_mountain=False, is_water=False, is_visible=True)
        for x in (0, 79)
    ]

    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            await dll.connect()
            await settle()
            for wraps in (True, False):
                dll.replies["get_visible_tiles"] = dict(
                    type="visible_tiles_result", map_width=80, map_height=52, map_wraps_x=wraps, tiles=tiles,
                )
                _, text = await call(client, "get_map", x=0, y=5, radius=2)
                assert ("(79,5) distance 1" in text) == wraps, text
    run(scenario())


def test_game_over_ends_the_wait_and_closes_the_game(tmp_path):
    def standing(player_id, civ, score, alive=True):
        return dict(player_id=player_id, team=player_id, civ=civ, is_human=player_id == 0, alive=alive, score=score, cities=3)

    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            dll.auto_next_turn = False
            waiting = asyncio.create_task(call(client, "end_turn", turn=12, code=game.turn_code(12)))
            await settle()
            await dll.push(
                type="game_over", game_id=GAME_ID, turn=12, winner_team=1, victory_type="VICTORY_SPACE_RACE",
                players=[standing(0, "France", 310), standing(1, "Rome", 900), standing(2, "Greece", 0, alive=False)],
            )
            ok, text = await waiting
            assert ok, text
            assert "Rome won by space race victory." in text
            assert "- France (you): 310, 3 cities" in text and "- Greece, eliminated: 0" in text
            for tool, args in (("get_briefing", {}), ("wait_for_turn", {}), ("end_turn", {"turn": 13, "code": ""})):
                assert "Rome won" in (await call(client, tool, **args))[1]
            ok, text = await call(client, "choose_research", tech_id=3)
            assert not ok and "The game is over" in text

    run(scenario())


def test_reload_of_an_older_save_ends_the_wait(tmp_path):
    async def scenario():
        async with playing(tmp_path) as (game, dll, client):
            await dll.connect()
            dll.auto_next_turn = False
            waiting = asyncio.create_task(call(client, "end_turn", turn=12, code=game.turn_code(12)))
            await settle()
            await dll.close()
            await settle()
            dll.turn, dll.active = 10, True
            await dll.connect()
            ok, text = await waiting
            assert ok and "# Turn 10" in text

    run(scenario())


def test_decisions_list_their_options_and_how_to_settle_them(tmp_path):
    vote = {
        "kind": "league_vote", "votes": 3,
        "options": [
            {"option": "enact:4:1", "name": "Yes", "group": "Ban Luxury: Wine"},
            {"option": "enact:4:0", "name": "No", "group": "Ban Luxury: Wine"},
            {"option": "abstain", "name": "Do not cast these votes"},
        ],
    }

    async def scenario():
        async with playing(tmp_path) as (_, dll, client):
            dll.replies["get_decisions"] = {"type": "decisions_result", "player_id": 0, "decisions": [vote]}
            await dll.connect()
            ok, text = await call(client, "get_decisions")
            assert ok and "league vote, 3 votes to cast" in text
            assert "Ban Luxury: Wine:\n- enact:4:1: Yes\n- enact:4:0: No" in text
            await call(client, "choose_decision", kind="league_vote", option="enact:4:1", votes=3)
            sent = dll.received[-1]
            assert (sent["type"], sent["option"], sent["votes"]) == ("choose_decision", "enact:4:1", 3)

    run(scenario())
