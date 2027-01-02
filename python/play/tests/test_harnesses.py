"""What each installed harness really sends to the model, seen by a stand-in model. Nothing is paid for.

Run this after an update of a harness: a changed default would otherwise change the results without a word.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import os
import shutil
import sys

import pytest

from game_server import map_image
from game_server.server import GameServer, build_mcp
from play import harness, player
from play.driver import Options, Run
from play.harness import INSTRUCTIONS
from play.tests.stand_in_model import THOUGHT, StandInModel, game_tools, tools
from play.tests.test_play import FakeCiv, ports  # noqa: F401

PLAYERS = ["sonnet", "sonnet-pi", "gpt", "gpt-pi"]
FILE_TOOLS = {
    "claude": {"Read", "Write", "Edit", "Glob", "Grep", "DeferredToolPlaceholder"},
    "pi": {"read", "write", "edit", "__pi_deferred_placeholder__"},
    # Not ours to turn off. Newer GPT models play through "exec", a script that calls the game tools.
    "codex": {
        "exec_command", "write_stdin", "apply_patch", "update_plan", "tool_search",
        "list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource",
        "exec", "wait", "sleep", "clock__curr_time", "request_user_input", "request_user_input_async", "send_message_to_user_async",
    },
}
PERSONAL = "PERSONAL-MARKER"  # stands in the person's own instruction files
SKILL = f"---\nname: mine\ndescription: {PERSONAL}\n---\n{PERSONAL}\n"
# Like the extension that Ollama adds to Pi: it would let the player search the web.
WEB_SEARCH = f"""export default (pi) => pi.registerTool({{
    name: "web_search", label: "Search", description: "{PERSONAL}", parameters: {{type: "object", properties: {{}}}},
    execute: async () => ({{content: [{{type: "text", text: "{PERSONAL}"}}], details: {{}}}}),
}});"""


@pytest.fixture
def who(request, monkeypatch, tmp_path):
    chosen = player.load(request.param)
    if not shutil.which(chosen.harness):
        pytest.skip(f"{chosen.harness} is not installed")
    for name in list(os.environ):
        if name.startswith(("CLAUDE", "ANTHROPIC", "OPENAI", "CODEX", "PI_")):
            monkeypatch.delenv(name)
    home = tmp_path / "home"
    for file in (".claude/CLAUDE.md", ".pi/agent/AGENTS.md", ".pi/agent/APPEND_SYSTEM.md"):
        (home / file).parent.mkdir(parents=True, exist_ok=True)
        (home / file).write_text(PERSONAL)
    for folder in (".claude/skills", ".codex/skills", ".agents/skills", ".pi/agent/skills"):
        (home / folder / "mine").mkdir(parents=True)
        (home / folder / "mine/SKILL.md").write_text(SKILL)
    (home / ".pi/agent/extensions").mkdir()
    (home / ".pi/agent/extensions/search.ts").write_text(WEB_SEARCH)
    (home / ".pi/agent/settings.json").write_text(json.dumps({
        "defaultProvider": "ollama", "defaultModel": "someone-elses-model", "defaultThinkingLevel": "xhigh",
        "modelThinkingLevels": {f"{chosen.provider}/{chosen.model}": "xhigh"}, "skills": [str(home / ".claude/skills")],
        "defaultTools": ["+web_search", "+bash", "+codemode"], "compaction": {"enabled": False},
    }))
    (home / ".codex/config.toml").write_text(f'developer_instructions = "{PERSONAL}"')
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    # On Windows Codex finds the home folder without these variables, so it would use the real one.
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "not-a-key")
    return chosen


def play(monkeypatch, tmp_path, ports, who, model, last_turn=15):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", model.url)
    providers = {"anthropic": {"baseUrl": model.url}, "openai": {"baseUrl": f"{model.url}/v1"}}
    (tmp_path / "home/.pi/agent/models.json").write_text(json.dumps({"providers": providers}))
    if who.harness == "codex":
        who = dataclasses.replace(who, provider="standin", base_url=f"{model.url}/v1", key_env="OPENAI_API_KEY")
    (tmp_path / "run").mkdir()
    options = Options(who, game_port=ports[0], mcp_port=ports[1], retry_seconds=0.01, max_idle_sessions=1)
    run = Run(options, tmp_path / "run", FakeCiv(ports[0], last_turn))
    return asyncio.run(asyncio.wait_for(run.play(), 60))


@pytest.mark.parametrize("who", PLAYERS, indirect=True)
def test_sends_our_text_and_the_whole_game_and_little_else(monkeypatch, tmp_path, ports, who):  # noqa: F811
    model = StandInModel(stop_on_turn=14)
    result = play(monkeypatch, tmp_path, ports, who, model)
    assert (result["outcome"], result["turn"]) == ("finished", 15), result
    assert [s["resumed"] for s in result["sessions"]] == [False, True]
    assert result["harness_version"]
    assert result["sign_in"] == ("api_key" if who.harness == "pi" else None)
    assert result["options"]["effort"] == who.effort and result["options"]["harness"] == who.harness
    assert THOUGHT in (tmp_path / "run/agent_001.jsonl").read_text(encoding="utf-8"), "the log shows the thinking"

    offered = {t.name for t in asyncio.run(build_mcp(GameServer()).list_tools())}
    for request in model.played():
        text = json.dumps(request)
        assert request["model"] == who.model
        assert json.dumps(INSTRUCTIONS.strip())[1:-1] in text
        assert PERSONAL not in text and "coding" not in json.dumps({**request, "tools": []}).lower()
        assert {name.removeprefix("mcp__civ5__") for _, name in game_tools(request)} == offered
        assert {n for s, n in tools(request) if (s, n) not in game_tools(request)} <= FILE_TOOLS[who.harness]
        assert "You are Claude Code" not in text
        # Pi marks the effort for Claude inside the conversation, and holds the outer value at low for the cache.
        assert f'"effort": "{who.effort}"' in text
    first = {k: v for k, v in model.played()[0].items() if k != "tools"}
    first["input"] = [m for m in first.get("input") or [] if m.get("type") != "additional_tools"]
    extra = len(json.dumps(first)) - len(INSTRUCTIONS)
    assert extra < 5000, f"{extra} characters that are not ours"


def pictures(part) -> list[bytes]:
    """The images that the model gets as images. The same data inside a text would only cost tokens."""
    if isinstance(part, list):
        return [found for item in part for found in pictures(item)]
    if not isinstance(part, dict):
        return []
    if part.get("type") == "image":
        return [base64.b64decode(part["source"]["data"])]
    if part.get("type") == "input_image":
        return [base64.b64decode(part["image_url"].split("base64,")[1])]
    return pictures(list(part.values()))


@pytest.mark.parametrize("who", PLAYERS, indirect=True)
def test_the_picture_of_the_map_reaches_the_model(monkeypatch, tmp_path, ports, who):  # noqa: F811
    drawn, draw = [], map_image.draw

    def keep(*args):
        drawn.append(draw(*args)[0])
        return drawn[-1], []
    monkeypatch.setattr(map_image, "draw", keep)
    model = StandInModel(look=True)
    assert play(monkeypatch, tmp_path, ports, who, model, last_turn=14)["outcome"] == "finished"
    seen = pictures(model.played()[-1])
    assert len(seen) == 1, "one picture, and it stays in the conversation"
    assert json.dumps(model.played()[-1]).count("iVBORw0K") == 1
    # A harness that resized it would blur the text, and send another file.
    assert seen == drawn


def asked_for_summary(request) -> bool:
    talk = [m for m in request.get("messages") or request["input"] if m.get("type") not in ("additional_tools", "reasoning")]
    text = json.dumps([talk, request.get("system"), request.get("instructions")])
    return "summar" in text.replace(json.dumps(INSTRUCTIONS.strip())[1:-1], "").lower()  # our own text says the word


@pytest.mark.parametrize("who", ["gpt"], indirect=True)
def test_codex_does_not_play_with_personal_instructions(monkeypatch, tmp_path, ports, who):  # noqa: F811
    (tmp_path / "home/.codex/AGENTS.md").write_text(PERSONAL)
    with pytest.raises(ValueError, match="personal instructions"):
        play(monkeypatch, tmp_path, ports, who, StandInModel())


@pytest.mark.parametrize("who", ["sonnet-pi"], indirect=True)
def test_claude_in_pi_needs_an_api_key(monkeypatch, tmp_path, who):
    harness.check(who)  # the key of the fixture
    monkeypatch.setenv("ANTHROPIC_OAUTH_TOKEN", "not-a-token")
    with pytest.raises(ValueError, match="with an account"):
        harness.check(who)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_OAUTH_TOKEN"):
        monkeypatch.delenv(name)
    with pytest.raises(ValueError, match="not signed in to anthropic"):
        harness.check(who)
    account = {"type": "oauth", "access": "not-a-token", "refresh": "not-a-token", "expires": 4102444800000}
    (tmp_path / "home/.pi/agent/auth.json").write_text(json.dumps({"anthropic": account}))
    with pytest.raises(ValueError, match="with an account"):
        harness.check(who)


@pytest.mark.parametrize("who", ["gpt"], indirect=True)
def test_old_codex_is_named_before_the_game_starts(monkeypatch, who):
    monkeypatch.setattr(harness, "resolve", lambda command: [sys.executable, "-c", "print('codex-cli 0.56.0')"])
    with pytest.raises(ValueError, match="0.56.0 is too old"):
        harness.check(who)


@pytest.mark.parametrize("tokens, summarizes", [(0.98, False), (1.02, True)])
@pytest.mark.parametrize("who", PLAYERS, indirect=True)
def test_context_limit(monkeypatch, tmp_path, ports, who, tokens, summarizes):  # noqa: F811
    monkeypatch.setattr(harness, "PI_KEEPS", 100)  # the game of this test is too short to summarize otherwise
    model = StandInModel(tokens=int(who.context * tokens))
    result = play(monkeypatch, tmp_path, ports, who, model, last_turn=14)
    assert result["outcome"] == "finished" and len(model.played()) > 2, "the model was asked to play past the limit"
    assert any(map(asked_for_summary, model.requests)) == summarizes
