"""How to run each agent harness on the Game Server's MCP tools.

The harness does the loop, the context and the model calls (D8). This module
knows only its command line and its config files.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

SERVER = "civ5"

INSTRUCTIONS = """\
# Civilization V

You are playing one civilization in a full game of Civilization V, from the first turn to the end of the game.
The game is live, and your moves go through the `civ5` tools. Nobody else is at the keyboard: how you play is up to you.

- `get_briefing` shows your turn. The other `get_*` tools show more: the map, cities, units, research, policies.
- IDs are printed next to names. Look them up, do not guess.
- Give a unit its destination, not the next step. It keeps walking on later turns.
- `end_turn` waits while the others move, then returns the next turn's briefing. If something still needs a decision, it says what.
- If a decision has no tool, `force_end_turn` passes over what the game lets you pass over.
- You win by conquest, science, culture, diplomacy, or the highest score when time runs out.

This folder is yours. The game is much longer than your context, so whatever you want to remember later, write to a
file here, for example `notes.md`. How you use it is up to you.
"""

START = "Your game of Civilization V is waiting. Read the notes in this folder if there are any, then play."
RESUME = "The game is still going, and it is turn {turn}. Carry on playing."


@dataclass(frozen=True)
class Harness:
    instruction_file: str
    setup: Callable[[Path, str, float], None]
    command: Callable[[Path, Optional[str], bool, str], list[str]]  # workspace, model, resume, prompt
    env: dict[str, str]


def _claude_setup(workspace: Path, url: str, wait: float) -> None:
    server = {"type": "http", "url": url, "timeout": int(wait * 1000)}
    (workspace / ".mcp.json").write_text(json.dumps({"mcpServers": {SERVER: server}}, indent=2))


def _claude_command(workspace: Path, model: Optional[str], resume: bool, prompt: str) -> list[str]:
    return [
        "claude", "-p", prompt, *(["--continue"] if resume else []), *(["--model", model] if model else []),
        "--output-format", "stream-json", "--verbose",
        "--strict-mcp-config", "--mcp-config", str(workspace / ".mcp.json"),
        # The person's own settings, hooks and instructions stay out of the game.
        "--setting-sources", "project",
        "--tools", "Read,Write,Edit,Glob,Grep",
        "--allowedTools", f"mcp__{SERVER},Read(./**),Edit(./**)", "--permission-mode", "dontAsk",
    ]


def _codex_setup(workspace: Path, url: str, wait: float) -> None:
    folder = workspace / ".codex-game"
    folder.mkdir(exist_ok=True)
    (folder / "server.json").write_text(json.dumps({"url": url, "tool_timeout_sec": wait}))


def _codex_command(workspace: Path, model: Optional[str], resume: bool, prompt: str) -> list[str]:
    server = json.loads((workspace / ".codex-game" / "server.json").read_text())
    settings = [
        f'mcp_servers.{SERVER}.url="{server["url"]}"',
        f"mcp_servers.{SERVER}.tool_timeout_sec={server['tool_timeout_sec']}",
        f'mcp_servers.{SERVER}.default_tools_approval_mode="approve"',
        f"mcp_servers.{SERVER}.required=true",
        'approval_policy="never"', 'sandbox_mode="workspace-write"', 'web_search="disabled"',
    ]
    options = [part for setting in settings for part in ("-c", setting)]
    options += ["--json", "--skip-git-repo-check", *(["--model", model] if model else [])]
    return ["codex", "exec", *options, *(["resume", "--last"] if resume else []), prompt]


def _pi_setup(workspace: Path, url: str, wait: float) -> None:
    (workspace / ".pi").mkdir(exist_ok=True)
    server = {"url": url, "exposure": "direct", "timeout": int(wait)}
    (workspace / ".pi" / "mcp.json").write_text(json.dumps({"mcpServers": {SERVER: server}}, indent=2))


def _pi_command(workspace: Path, model: Optional[str], resume: bool, prompt: str) -> list[str]:
    return [
        "pi", *(["--continue"] if resume else []), *(["--model", model] if model else []),
        "--mode", "json", "--tools", f"read,write,edit,mcp__{SERVER}__*", "-p", prompt,
    ]


HARNESSES = {
    "claude": Harness("CLAUDE.md", _claude_setup, _claude_command, {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}),
    "codex": Harness("AGENTS.md", _codex_setup, _codex_command, {}),
    "pi": Harness("AGENTS.md", _pi_setup, _pi_command, {}),
}


def prepare(name: str, workspace: Path, url: str, wait: float) -> Harness:
    """Make the agent's folder. Files from an earlier part of the same run stay."""
    harness = HARNESSES[name]
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / harness.instruction_file).write_text(INSTRUCTIONS, encoding="utf-8")
    harness.setup(workspace, url, wait)
    return harness


def environment(harness: Harness) -> dict[str, str]:
    # A harness started from inside Claude Code must not think it is a part of that session.
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_SESSION")}
    return {**env, **harness.env}


def resolve(command: list[str]) -> list[str]:
    """Windows starts .cmd files only by their full path."""
    path = shutil.which(command[0])
    if path is None:
        raise FileNotFoundError(f"{command[0]} is not installed")
    return [path, *command[1:]]
