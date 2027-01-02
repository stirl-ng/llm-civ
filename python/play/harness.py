"""How to run each agent harness on the Game Server's MCP tools.

The harness does the loop, the context and the model calls (D8). This module
knows only its command line and its config files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .player import Player

SERVER = "civ5"

INSTRUCTIONS = """\
# Civilization V

You are playing one civilization in a full game of Civilization V: Brave New World, from the first turn to the last.
The game is live, and your moves go through the `civ5` tools. Nobody else is at the keyboard, and nobody is there to
answer a question. What you aim for and how you play are up to you.

The game runs with the Community Patch, which changes some rules and numbers. Where a tool and your memory of the game
disagree, go by the tool.

## How a turn goes

`end_turn` waits while the others move, then returns the briefing of your next turn. So one briefing leads to the next,
and `get_briefing` is there for a second look. Between two briefings you can look at anything and give any number of
orders. Looking costs no game time.

- IDs are printed next to names.
- Orders that do not depend on each other can go out together, and `end_turn` can be the last of them. Then the turn ends
  before you have read how the orders went. Where that matters, as in a fight, look first. If a unit still needs orders,
  the turn does not end, and the reply names the unit.
- Give a unit its destination, not the next step. It keeps walking on later turns, and a worker keeps building.
- Workers and other civilians stop what they are doing when enemies come close. The briefing then lists them again.
- A melee unit attacks by moving onto the enemy. Ranged units and cities fire from where they are.

## What the game tells you, and what it does not

The last list of a briefing is what holds up the turn: units without orders, a city with nothing to produce, no research,
and the like. That is only what the game insists on. The list before it has some of what is open and can wait for as long
as you leave it, such as purchases and free trade routes.

The briefing does not cover everything. Units that sleep or stand fortified stay that way until you give them an order.
Land for another city, leaders, city-states, resources and the ways to win are on `get_settle_sites`, `get_diplomacy`,
`get_resources` and `get_victory_progress`, and the whole of a city is on `get_city`.

If something holds up the turn and no tool settles it, `force_end_turn` passes over what the game lets you pass over.

## How it ends

Conquest, science, culture and diplomacy can each win the game before the last turn. If nobody has won by then, the
highest score wins. `get_victory_progress` shows where everyone stands. Play goes on until a tool says that the game is
over. Sometimes the game restarts from an automatic save, and then you can find yourself a turn or two back.

## Your memory

The game is much longer than your context. Older parts of the conversation get replaced by a summary, perhaps several
times. This text and the files in this folder are what stays word for word. The folder is yours: a file such as
`notes.md` can hold your plans, what you found out, or anything else you want to have later. Whether and how you use it
is up to you.
"""

START = (
    "Your game of Civilization V is waiting. If there are notes in this folder, they are from you, earlier in this game. "
    "Play until the game is over."
)
RESUME = "The game is still going, and it is turn {turn}. Carry on playing until it is over."


PROMPT_FILE = "instructions.md"
# Claude Code summarizes this many tokens before the limit it is given (measured with 2.1.358).
CLAUDE_MARGIN = 33_000
PI_KEEPS = 20_000  # the newest tokens that Pi leaves out of its summary. This is its default


@dataclass(frozen=True)
class Harness:
    instruction_file: str  # what the harness reads on top of its own prompt
    setup: Callable[[Path, Player, str, float], None]
    command: Callable[[Path, Player, bool, str], list[str]]  # workspace, player, resume, prompt
    env: dict[str, str]


def _claude_setup(workspace: Path, player: Player, url: str, wait: float) -> None:
    server = {"type": "http", "url": url, "timeout": int(wait * 1000)}
    (workspace / ".mcp.json").write_text(json.dumps({"mcpServers": {SERVER: server}}, indent=2))


def _claude_command(workspace: Path, player: Player, resume: bool, prompt: str) -> list[str]:
    options = ["--continue"] if resume else []
    if player.model:
        options += ["--model", player.model]
    if player.effort:
        options += ["--effort", player.effort]
    if player.context:
        options += ["--autocompact", str(player.context + CLAUDE_MARGIN)]
    if player.prompt == "game":
        options += ["--system-prompt-file", str(workspace / PROMPT_FILE)]
    return [
        "claude", "-p", prompt, *options,
        "--output-format", "stream-json", "--verbose",
        # Without this the log has the thinking blocks, but empty. `claude --help` does not list it.
        "--thinking-display", "summarized",
        "--strict-mcp-config", "--mcp-config", str(workspace / ".mcp.json"),
        # The person's own settings, hooks and instructions stay out of the game.
        "--setting-sources", "project",
        "--tools", "Read,Write,Edit,Glob,Grep",
        "--allowedTools", f"mcp__{SERVER},Read(./**),Edit(./**)", "--permission-mode", "dontAsk",
    ]


def _codex_setup(workspace: Path, player: Player, url: str, wait: float) -> None:
    folder = workspace / ".codex-game"
    folder.mkdir(exist_ok=True)
    (folder / "server.json").write_text(json.dumps({"url": url, "tool_timeout_sec": wait}))


def _codex_command(workspace: Path, player: Player, resume: bool, prompt: str) -> list[str]:
    server = json.loads((workspace / ".codex-game" / "server.json").read_text())
    # Single quotes: on Windows the command passes through cmd.exe, which double quotes can confuse.
    settings = [
        f"mcp_servers.{SERVER}.url='{server['url']}'",
        f"mcp_servers.{SERVER}.tool_timeout_sec={server['tool_timeout_sec']}",
        f"mcp_servers.{SERVER}.default_tools_approval_mode='approve'",
        f"mcp_servers.{SERVER}.required=true",
        # Codex shows MCP tools only through a search, unless that way is closed.
        f"mcp_servers.{SERVER}.omit_tools_from=['deferred']",
        # Summaries of the thinking, for the log.
        "model_reasoning_summary='auto'", "hide_agent_reasoning=false",
        "approval_policy='never'", "sandbox_mode='workspace-write'", "web_search='disabled'",
        # The shell stays: without it Codex can write its notes but not read them.
        "agents.enabled=false", "features.goals=false", "features.view_image=false", "skills.include_instructions=false",
    ]
    if player.effort:
        settings.append(f"model_reasoning_effort='{player.effort}'")
    if player.context:
        settings.append(f"model_auto_compact_token_limit={player.context}")
    if player.prompt == "game":
        settings += [f"model_instructions_file='{(workspace / PROMPT_FILE).as_posix()}'", "project_doc_max_bytes=0"]
    if player.base_url:
        provider = player.provider or "custom"
        settings += [
            f"model_provider='{provider}'", f"model_providers.{provider}.name='{provider}'",
            f"model_providers.{provider}.base_url='{player.base_url}'", f"model_providers.{provider}.wire_api='responses'",
        ]
        if player.key_env:
            settings.append(f"model_providers.{provider}.env_key='{player.key_env}'")
    options = [part for setting in settings for part in ("-c", setting)]
    options += ["--json", "--skip-git-repo-check", "--ignore-user-config"]
    if player.model:
        options += ["--model", player.model]
    return ["codex", "exec", *options, *(["resume", "--last"] if resume else []), prompt]


def _pi_setup(workspace: Path, player: Player, url: str, wait: float) -> None:
    (workspace / ".pi").mkdir(exist_ok=True)
    server = {"url": url, "exposure": "direct", "timeout": int(wait)}
    (workspace / ".pi" / "mcp.json").write_text(json.dumps({"mcpServers": {SERVER: server}}, indent=2))
    if player.context:
        # Pi counts from the other end: how much of the model's window stays free.
        reserve = player.model_window - player.context
        settings = {"compaction": {"enabled": True, "reserveTokens": reserve, "keepRecentTokens": PI_KEEPS}}
        (workspace / ".pi" / "settings.json").write_text(json.dumps(settings, indent=2))


def _pi_command(workspace: Path, player: Player, resume: bool, prompt: str) -> list[str]:
    # Without --approve Pi skips the .pi folder, and the player has no game tools.
    # The person's own extensions, skills and instructions stay out of the game.
    options = ["--approve", "--no-extensions", "-e", "builtin:mcp", "--no-skills", "--no-prompt-templates"]
    if resume:
        options.append("--continue")
    if player.provider:
        options += ["--provider", player.provider]
    if player.model:
        options += ["--model", player.model]
    if player.effort:
        options += ["--thinking", player.effort]
    if player.prompt == "game":
        options += ["--system-prompt", str(workspace / PROMPT_FILE), "--append-system-prompt", "", "--no-context-files"]
    return ["pi", *options, "--mode", "json", "--tools", f"read,write,edit,mcp__{SERVER}__*", "-p", prompt]


HARNESSES = {
    "claude": Harness("CLAUDE.md", _claude_setup, _claude_command, {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}),
    "codex": Harness("AGENTS.md", _codex_setup, _codex_command, {}),
    "pi": Harness("AGENTS.md", _pi_setup, _pi_command, {}),
}


def check(player: Player) -> None:
    """Find what would spoil the run, before the game starts."""
    if player.harness == "pi":
        _check_pi(player)
    if player.harness != "codex":
        return
    known = subprocess.run(resolve(["codex", "exec", "--help"]), capture_output=True, text=True, timeout=30)
    if "--ignore-user-config" not in known.stdout:
        raise ValueError(f"{version('codex') or 'This Codex'} is too old to play. Update it: npm install -g @openai/codex")
    if player.prompt != "game":
        return
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for name in ("AGENTS.override.md", "AGENTS.md"):
        if (home / name).exists():
            raise ValueError(
                f"Codex would play with the personal instructions in {home / name}, and it has no switch for that. "
                "Set CODEX_HOME to another folder, run `codex login` once, and start again"
            )


def _pi_sign_in(player: Player) -> dict[str, str]:
    """Whether and how Pi is signed in to the provider, without the credential."""
    command = resolve(["pi", "auth", "check", "--provider", player.provider, "--json", "--no-refresh"])
    done = subprocess.run(command, capture_output=True, text=True, timeout=30)
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError:
        raise ValueError(f"Pi did not say how it is signed in: {done.stderr.strip()}") from None


def _check_pi(player: Player) -> None:
    found = _pi_sign_in(player)
    if found.get("status") != "ready":
        raise ValueError(f"Pi is not signed in to {player.provider}. Run `pi auth login {player.provider} --api-key`")
    # Signed in with a Claude account, Pi tells the model that it is Claude Code. And a Claude plan is for
    # Anthropic's own apps: https://code.claude.com/docs/en/legal-and-compliance
    # Pi calls an account token from the environment an api_key too.
    token = "ANTHROPIC_OAUTH_TOKEN" in os.environ or "sk-ant-oat" in os.environ.get("ANTHROPIC_API_KEY", "")
    if player.provider == "anthropic" and (token or found.get("authType") != "api_key"):
        raise ValueError(
            "Pi is signed in to Claude with an account, not with an API key. Run `pi auth login anthropic --api-key`, "
            "and unset ANTHROPIC_OAUTH_TOKEN if it is set"
        )


def sign_in(player: Player) -> Optional[str]:
    """"api_key" or "oauth", for the results. Only Pi says it."""
    return _pi_sign_in(player).get("authType") if player.harness == "pi" else None


def prepare(player: Player, workspace: Path, url: str, wait: float, about: str = "") -> Harness:
    """Make the agent's folder. Files from an earlier part of the same run stay.

    `about` tells the player which game this is. It goes into the instructions, because those outlast every summary.
    """
    harness = HARNESSES[player.harness]
    workspace.mkdir(parents=True, exist_ok=True)
    file = PROMPT_FILE if player.prompt == "game" else harness.instruction_file
    (workspace / file).write_text(f"{INSTRUCTIONS}\n{about}\n" if about else INSTRUCTIONS, encoding="utf-8", newline="\n")
    harness.setup(workspace, player, url, wait)
    return harness


def version(name: str) -> Optional[str]:
    """What the installed harness calls its version. An update can change how a player plays."""
    try:
        done = subprocess.run(resolve([name, "--version"]), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout.strip() or done.stderr.strip()) or None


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
