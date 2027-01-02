"""Plays one game to its end with nobody watching.

Two loops run side by side. One keeps Civ V up: it restarts a crashed or
frozen game from the newest autosave. The other keeps the agent playing: when
the harness stops before the game is over, it starts it again. Neither makes
a move in the game (D9).
"""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from game_server.bridge import BridgeError
from game_server.server import GameServer, build_mcp

from . import harness as harnesses
from .civ import Civ, CivError, NewGame
from .player import Player

logger = logging.getLogger(__name__)

WATCH_SECONDS = 5.0  # how often to look whether the Civ V process is still there


class GaveUp(Exception):
    """The run cannot go on. The message says why."""


@dataclass
class Options:
    player: Player
    save: Optional[str] = None  # file name of a modded save; None starts a new game
    new_game: NewGame = field(default_factory=NewGame)
    stop_at_turn: Optional[int] = None
    stop_below_benchmarks: bool = False  # end a test run that still falls short 10 turns after it first did
    game_port: int = 8770
    mcp_port: int = 8771
    load_seconds: float = 420.0  # from the launch to hello
    silent_seconds: float = 300.0  # no message at all, not even a heartbeat: the game hangs
    stuck_seconds: float = 900.0  # alive, but the next turn does not start: a screen waits for a click
    max_restarts: int = 3  # in a row, with no new turn in between
    max_idle_sessions: int = 5  # in a row, with no new turn in between
    retry_seconds: float = 30.0  # doubles with each idle session, for rate limits and outages
    turn_wait: float = 600.0
    goodbye_seconds: float = 180.0  # for the agent to stop by itself at the end, so that it reports its usage


class Run:
    def __init__(self, options: Options, folder: Path, civ: Civ):
        self.options = options
        self.folder = folder
        self.civ = civ
        self.game = GameServer(turn_wait=options.turn_wait, log_dir=folder)
        self.game.stop_at_turn = options.stop_at_turn
        self.started = time.time()
        self.sessions: list[dict[str, Any]] = []
        self.restarts: list[dict[str, Any]] = []
        harnesses.check(options.player)
        self.harness_version = harnesses.version(options.player.harness)
        self.sign_in = harnesses.sign_in(options.player)
        self.turn = -1  # the highest turn reached
        self.failure: Any = None  # the scorecard's verdict while the run is below its benchmarks
        if options.stop_below_benchmarks:
            from scorecard.checkup import judge  # only this option needs the scorecard

            self._judge = judge

    async def play(self) -> dict[str, Any]:
        """Play until the game is over, the turn limit, or a failure. Return the result."""
        options, state = self.options, self.game.state
        mcp = build_mcp(self.game)
        for tool in options.player.without:
            mcp.remove_tool(tool)  # raises on a name that does not exist
        await self.game.bridge.start(port=options.game_port)
        server = asyncio.create_task(
            mcp.run_streamable_http_async(
                host="127.0.0.1", port=options.mcp_port, session_idle_timeout=None
            )
        )
        turns, agent = asyncio.create_task(self._watch_turns()), asyncio.create_task(self._keep_agent())
        tasks = [server, turns, asyncio.create_task(self._keep_game()), agent]
        outcome, reason = "stopped", "interrupted"
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # raises what went wrong
            # Every tool now says that the play is over. Let the last session and the last reads end.
            await asyncio.wait([turns, agent], timeout=options.goodbye_seconds)
            if state.game_over:
                outcome, reason = "finished", "the game is over"
            elif server in done:
                outcome, reason = "failed", "the Game Server stopped"
            elif self.failure and self.failure.hopeless:
                outcome, reason = "stopped", str(self.failure)
            else:
                outcome, reason = "stopped", f"reached turn {self.turn}"
        except (GaveUp, CivError) as e:
            outcome, reason = "failed", str(e)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.game.bridge.stop()
            result = self._save_result(outcome, reason)
            await self.civ.stop()
        return result

    # --- The game ----------------------------------------------------------

    async def _watch_turns(self) -> None:
        """Return when the game is over or the turn limit is reached."""
        state = self.game.state
        while not state.game_over:
            if state.default_player is not None:
                active = state.player(state.default_player).active_turn
                if active is not None and active > self.turn:
                    self.turn = active
                    logger.info("Turn %s", active)
                    await self._log_standings()
                    if self.options.stop_below_benchmarks and await self._hopeless():
                        self.game.closed = f"This run stops at turn {active}, so your part is done. There is nothing more to play."
                        return
                    if self.options.stop_at_turn is not None and active >= self.options.stop_at_turn:
                        return
            await state.wait_change(60)

    async def _log_standings(self) -> None:
        """Read every civ's numbers into the game log for the scorecard. The agent never sees this."""
        try:
            await self.game.bridge.request({"type": "get_demographics"})
        except BridgeError as e:
            logger.warning("No standings for turn %s: %s", self.turn, e)

    async def _hopeless(self) -> bool:
        """Compare the run with the benchmarks. It gets time to show how the failure develops."""
        log, state = self.game.log.path(), self.game.state
        try:
            failure = await asyncio.to_thread(self._judge, log, self.options.new_game.speed, state.default_player)
        except Exception:  # a broken verdict must not end a good run
            logger.exception("No verdict on turn %s", self.turn)
            return False
        if failure and not self.failure:
            logger.warning("Below the benchmarks since turn %s: %s", failure.since, failure)
        elif self.failure and not failure:
            logger.info("Above the benchmarks again on turn %s", self.turn)
        self.failure = failure
        return bool(failure and failure.hopeless)

    async def _keep_game(self) -> None:
        settings = self._first_settings()
        failures, failed_turn = 0, self.turn
        while True:
            self.civ.start(settings)
            problem = await self._watch_game()
            await self.civ.stop()
            failures = failures + 1 if failed_turn == self.turn else 1
            failed_turn = self.turn
            save = self.civ.latest_save(since=self.started)
            self.restarts.append({"turn": self.turn, "problem": problem, "save": save.name if save else None})
            logger.warning("%s on turn %s. Restarting from %s", problem, self.turn, save or "the start")
            if failures > self.options.max_restarts:
                raise GaveUp(f"{problem}, {failures} times in a row on turn {self.turn}")
            settings = {"save": save.name} if save else self._first_settings()

    def _first_settings(self) -> dict[str, Any]:
        return {"save": self.options.save} if self.options.save else asdict(self.options.new_game)

    async def _watch_game(self) -> str:
        """Return what is wrong with the game, once something is."""
        state, bridge = self.game.state, self.game.bridge
        launched = last_turn = time.monotonic()
        connected = False
        while True:
            await state.wait_change(WATCH_SECONDS)
            if state.connected:
                connected = True
            now = time.monotonic()
            if connected:
                if not self.civ.running():
                    return "Civ V crashed"
                if now - (bridge.last_heard or now) > self.options.silent_seconds:
                    return "Civ V stopped answering"
                # Only the time between turns counts. The agent may think as long as it likes.
                if state.default_player is None or state.player(state.default_player).active_turn is not None:
                    last_turn = now
                elif now - last_turn > self.options.stuck_seconds:
                    return "The next turn did not start"
                continue
            failed = [line for line in self.civ.startup_log() if line.startswith("FAILED")]
            if failed:
                return f"Civ V could not start the game: {failed[-1]}"
            if now - launched > self.options.load_seconds:
                seen = self.civ.startup_log()
                return f"Civ V did not load the game (last step: {seen[-1] if seen else 'none'})"
            if now - launched > 60 and not self.civ.running():
                return "Civ V closed while it was starting"

    # --- The agent ---------------------------------------------------------

    async def _keep_agent(self) -> None:
        options, state = self.options, self.game.state
        workspace = self.folder / "workspace"
        url = f"http://127.0.0.1:{options.mcp_port}/mcp"
        while not (state.connected and state.default_player is not None):
            await state.wait_change(60)
        # Longer than end_turn waits, so that the harness never cuts a call off.
        harness = harnesses.prepare(options.player, workspace, url, options.turn_wait + 300, await self.game.about())
        idle, resume = 0, False
        while True:
            if self.game.over():
                return
            while not (state.connected and state.default_player is not None):
                await state.wait_change(60)
            before = self.turn
            prompt = harnesses.RESUME.format(turn=self.turn) if resume else harnesses.START
            code = await self._session(harness, workspace, prompt, resume)
            if self.game.over():
                return
            if self.turn > before:
                idle = 0
            else:
                idle += 1
                if idle > options.max_idle_sessions:
                    raise GaveUp(f"the agent stopped {idle} times in a row without ending turn {self.turn}")
                await asyncio.sleep(options.retry_seconds * 2 ** (idle - 1))
            # After an error the old conversation can be the problem, for example when it is too long.
            resume = code == 0

    async def _session(self, harness: harnesses.Harness, workspace: Path, prompt: str, resume: bool) -> int:
        number = len(self.sessions) + 1
        command = harnesses.resolve(harness.command(workspace, self.options.player, resume, prompt))
        log = self.folder / f"agent_{number:03}.jsonl"
        session = {"log": log.name, "resumed": resume, "from_turn": self.turn}
        self.sessions.append(session)
        logger.info("Agent session %s starts on turn %s", number, self.turn)
        with open(log, "wb") as output, open(log.with_suffix(".err"), "wb") as errors:
            process = await asyncio.create_subprocess_exec(
                *command, cwd=workspace, env=harnesses.environment(harness),
                stdin=asyncio.subprocess.DEVNULL, stdout=output, stderr=errors,
            )
            try:
                code = await process.wait()
            except asyncio.CancelledError:
                process.kill()
                await process.wait()
                session.update(to_turn=self.turn, exit_code=None)
                raise
        session.update(to_turn=self.turn, exit_code=code)
        logger.info("Agent session %s ended on turn %s with code %s", number, self.turn, code)
        return code

    # --- The result --------------------------------------------------------

    def _save_result(self, outcome: str, reason: str) -> dict[str, Any]:
        state = self.game.state
        # The player's settings sit next to the others, where the scorecard reads them.
        options = asdict(self.options)
        player = options.pop("player")
        result = {
            "outcome": outcome,
            "reason": reason,
            "turn": self.turn,
            "hours": round((time.time() - self.started) / 3600, 2),
            "commit": _commit(),
            "game_id": state.game_id,
            "player_id": state.default_player,
            "game_over": state.game_over,
            "options": {**options, **player, "player": player["name"]},
            "harness_version": self.harness_version,
            "sign_in": self.sign_in,
            "sessions": self.sessions,
            "restarts": self.restarts,
            "below_benchmarks": {"since": self.failure.since, "reason": str(self.failure)} if self.failure else None,
        }
        (self.folder / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result


def _commit() -> Optional[str]:
    """The commit of this code, with "-dirty" when files differ from it."""
    command = ["git", "describe", "--always", "--dirty", "--abbrev=12", "--exclude=*"]
    try:
        done = subprocess.run(command, cwd=Path(__file__).parent, capture_output=True, text=True)
    except OSError:
        return None
    return done.stdout.strip() or None
