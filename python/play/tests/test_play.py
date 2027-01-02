"""The driver against a fake Civ V and a scripted agent that talks real MCP."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from game_server.tests.fake_dll import GAME_ID, FakeDll
from play import driver, harness
from play.civ import NewGame, build_script
from play.driver import Options, Run
from play.player import Player

# Ends turns until the server says the game is over, or until it has ended `limit` turns.
AGENT = """
import asyncio, re, sys
from mcp import Client
async def main(url, limit):
    async with Client(url) as client:
        text = (await client.call_tool("get_briefing", {})).content[0].text
        for _ in range(limit):
            if "game is over" in text or "This run stops" in text:
                print("goodbye")
                return
            turn, code = re.search(r'turn=(\\d+), code="(\\w+)"', text).groups()
            text = (await client.call_tool("end_turn", {"turn": int(turn), "code": code})).content[0].text
asyncio.run(main(sys.argv[1], int(sys.argv[2])))
"""


class FakeCiv:
    """Starts a FakeDll where Civ V would start. `crash_at` closes it on those turns, once each."""

    def __init__(self, port: int, last_turn: int, crash_at: tuple[int, ...] = (), broken: bool = False, stuck_at: int = 0):
        self.port, self.last_turn, self.crash_at, self.broken = port, last_turn, list(crash_at), broken
        self.stuck_at = stuck_at  # the turn that never starts, the first time
        self.starts: list[dict] = []
        self.up = False
        self.reached = 12

    def start(self, settings):
        self.starts.append(settings)
        self.up = True
        if not self.broken:
            self.task = asyncio.create_task(self._play())

    async def _play(self):
        dll = FakeDll(self.port, turn=self.reached - 1 if len(self.starts) > 1 else 12)
        dll.auto_next_turn = False
        dll.game_start = {"civilization": "French Empire", "leader": "Napoleon", "uniques": ["Musketeer"]}
        ended = asyncio.Queue()

        def end(request):
            ended.put_nowait(request["turn"])
            return {"type": "turn_end_ack", "turn": request["turn"], "player_id": 0}

        dll.replies["end_turn"] = end
        await dll.connect()
        while True:
            turn = await ended.get() + 1
            self.reached = max(self.reached, turn)
            if turn == self.stuck_at:
                self.stuck_at = 0
                self.dll = dll
                return
            if turn in self.crash_at:
                self.crash_at.remove(turn)
                await dll.close()
                self.up = False
                return
            if turn > self.last_turn:
                await dll.push(type="game_over", game_id=GAME_ID, turn=turn, winner_team=0, players=[])
                return
            await dll.start_turn(turn)

    def running(self):
        return self.up

    async def stop(self):
        self.up = False
        if dll := getattr(self, "dll", None):
            self.dll = None
            await dll.close()

    def startup_log(self):
        return ["automation script loaded", "FAILED: no such save"] if self.broken else []

    def latest_save(self, since):
        return None


@pytest.fixture
def ports(unused_ports=2):
    import socket

    sockets = [socket.create_server(("127.0.0.1", 0)) for _ in range(unused_ports)]
    numbers = [s.getsockname()[1] for s in sockets]
    for s in sockets:
        s.close()
    return numbers


def play(monkeypatch, tmp_path, ports, civ, turns_per_session=100, **options):
    script = tmp_path / "agent.py"
    script.write_text(AGENT)
    url = f"http://127.0.0.1:{ports[1]}/mcp"
    fake = harness.Harness(
        "AGENTS.md", lambda *_: None,
        lambda *_: [sys.executable, str(script), url, str(turns_per_session)], {},
    )
    monkeypatch.setitem(harness.HARNESSES, "fake", fake)
    monkeypatch.setenv("PYTHONPATH", ":".join(sys.path))
    player = Player("fake", "fake", without=options.pop("without", ()), tool_set=options.pop("tool_set", "all"))
    settings = Options(player, game_port=ports[0], mcp_port=ports[1], retry_seconds=0.01, **options)
    run = Run(settings, tmp_path, civ)
    result = asyncio.run(asyncio.wait_for(run.play(), 50))
    assert json.loads((tmp_path / "result.json").read_text())["outcome"] == result["outcome"]
    return result


def test_plays_until_the_game_is_over(monkeypatch, tmp_path, ports):
    result = play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=20))
    assert (result["outcome"], result["turn"]) == ("finished", 20)
    assert result["game_over"]["winner_team"] == 0
    log = [json.loads(line) for line in (tmp_path / f"game_{GAME_ID}.jsonl").read_text().splitlines()]
    assert sum(m["type"] == "demographics_result" for m in log) == 9  # turns 12 to 20
    assert result["commit"]
    text = (tmp_path / "workspace" / harness.PROMPT_FILE).read_text()
    assert text.startswith(harness.INSTRUCTIONS) and "You are Napoleon, leader of the French Empire." in text


def test_agent_that_stops_is_started_again(monkeypatch, tmp_path, ports):
    result = play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=15), turns_per_session=2)
    assert result["outcome"] == "finished"
    assert [s["resumed"] for s in result["sessions"]] == [False, True]


def test_crashed_game_is_restarted_and_the_agent_plays_on(monkeypatch, tmp_path, ports):
    civ = FakeCiv(ports[0], last_turn=16, crash_at=(14,))
    prepared, prepare = [], harness.prepare

    def prepare_and_take_notes(player, workspace, *args):
        made = prepare(player, workspace, *args)
        prepared.append((workspace / harness.PROMPT_FILE).read_text())
        (workspace / "notes.md").write_text("mine")
        return made

    monkeypatch.setattr(harness, "prepare", prepare_and_take_notes)
    result = play(monkeypatch, tmp_path, ports, civ)
    # The restart leaves the agent's folder alone: the instructions are written once, and the notes stay.
    assert [(tmp_path / "workspace" / harness.PROMPT_FILE).read_text()] == prepared
    assert (tmp_path / "workspace/notes.md").read_text() == "mine"
    assert result["outcome"] == "finished", result
    assert [r["problem"] for r in result["restarts"]] == ["Civ V crashed"]
    assert len(civ.starts) == 2 and len(result["sessions"]) == 1


def test_game_that_waits_for_a_click_is_restarted(monkeypatch, tmp_path, ports):
    monkeypatch.setattr(driver, "WATCH_SECONDS", 0.05)
    civ = FakeCiv(ports[0], last_turn=16, stuck_at=14)
    result = play(monkeypatch, tmp_path, ports, civ, stuck_seconds=0.5)
    assert result["outcome"] == "finished", result
    assert [r["problem"] for r in result["restarts"]] == ["The next turn did not start"]


def test_gives_up_on_an_agent_that_does_nothing(monkeypatch, tmp_path, ports):
    result = play(
        monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=15), turns_per_session=0, max_idle_sessions=1
    )
    assert result["outcome"] == "failed" and "without ending turn 12" in result["reason"]


def test_stops_at_the_turn_limit(monkeypatch, tmp_path, ports):
    result = play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=99), stop_at_turn=14)
    assert (result["outcome"], result["reason"]) == ("stopped", "reached turn 14")
    assert [s["exit_code"] for s in result["sessions"]] == [0], "the agent stops by itself, so its usage is logged"
    assert "goodbye" in (tmp_path / "agent_001.jsonl").read_text()


def test_agent_does_not_get_the_tools_left_out(monkeypatch, tmp_path, ports):
    result = play(
        monkeypatch, tmp_path, ports, FakeCiv(ports[0], 15), without=("end_turn",), tool_set="no-end", max_idle_sessions=0
    )
    assert (result["outcome"], result["turn"]) == ("failed", 12), "without end_turn the game cannot move on"
    assert result["options"]["tool_set"] == "no-end"


@dataclass
class Failure:
    since: int
    hopeless: bool

    def __str__(self):
        return "cities 1 of 3"


@pytest.mark.parametrize("recovers, end", [(False, "cities 1 of 3"), (True, "the game is over")])
def test_a_failing_run_gets_ten_more_turns(monkeypatch, tmp_path, ports, recovers, end):
    def judge(log, speed, player_id):
        assert (speed, player_id) == ("GAMESPEED_QUICK", 0)
        turn = max(json.loads(line).get("turn") or 0 for line in log.read_text().splitlines())
        if turn < 14 or (recovers and turn > 15):
            return None
        return Failure(14, turn >= 24)

    monkeypatch.setitem(sys.modules, "scorecard", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "scorecard.checkup", SimpleNamespace(judge=judge))
    result = play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], last_turn=30), stop_below_benchmarks=True)
    assert result["reason"] == end, result
    assert result["turn"] == (30 if recovers else 24)
    assert (result["below_benchmarks"] or {}).get("since") == (None if recovers else 14)
    assert [s["exit_code"] for s in result["sessions"]] == [0]


def test_gives_up_when_the_game_cannot_start(monkeypatch, tmp_path, ports):
    monkeypatch.setattr(driver, "WATCH_SECONDS", 0.01)
    result = play(monkeypatch, tmp_path, ports, FakeCiv(ports[0], 15, broken=True), max_restarts=1)
    assert result["outcome"] == "failed" and "no such save" in result["reason"]


@pytest.mark.skipif(not shutil.which("luac5.1") and not shutil.which("luac"), reason="no Lua compiler")
@pytest.mark.parametrize("settings", [{"save": 'a "b" \\ c.Civ5Save'}, vars(NewGame(civ="CIVILIZATION_ROME", map="Pangaea"))])
def test_automation_script_is_valid_lua(tmp_path, settings):
    script = tmp_path / "script.lua"
    script.write_text(build_script(settings))
    subprocess.run([shutil.which("luac5.1") or "luac", "-p", str(script)], check=True)
