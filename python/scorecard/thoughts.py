"""What the agent thought, said and wrote down on each turn, as far as its harness logs it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator, Optional

from .agent_logs import read_jsonl

Message = dict[str, Any]

# A turn starts when the agent gets its briefing. The agent logs have no turn numbers of their own.
BRIEFING = re.compile(r"^# Turn (\d+)", re.MULTILINE)


@dataclass
class Thought:
    turn: int
    kind: str  # thinks, says, writes, or note
    text: str


def read_thoughts(folder: Path, harness: Optional[str]) -> list[Thought]:
    read = {"claude": _claude, "codex": _codex, "pi": _pi}.get(harness or "")
    thoughts, turn = [], 0
    for path in sorted(folder.glob("agent_*.jsonl")) if read else []:
        for kind, text in read(read_jsonl(path)):
            if kind != "result":
                if text.strip():
                    thoughts.append(Thought(turn, kind, text.strip()))
            elif found := BRIEFING.search(text):
                turn = int(found[1])
    return thoughts


Event = tuple[str, str]  # the kind of a Thought, or "result" for what a game tool returned


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text") or "" for c in content or [] if isinstance(c, dict))


def _wrote(name: str, args: Message) -> Iterator[Event]:
    """A call that changes a file: the agent's notes."""
    path = str(args.get("file_path") or args.get("path") or "")
    if name.lower() == "write":
        yield "writes", f"{Path(path).name}: {args.get('content') or ''}"
    elif name.lower() == "edit":
        edits = args.get("edits") or [args]
        new = "\n".join(str(e.get("new_string") or e.get("newText") or "") for e in edits if isinstance(e, dict))
        yield "writes", f"{Path(path).name}: {new}"


def _claude(entries: Iterator[Message]) -> Iterator[Event]:
    game_calls = set()
    for entry in entries:
        if entry.get("type") == "system" and entry.get("subtype") == "compact_boundary":
            yield "note", "The harness summarized the conversation here."
        content = (entry.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            kind = block.get("type")
            if kind == "thinking":
                yield "thinks", block.get("thinking") or ""
            elif kind == "text" and entry["type"] == "assistant":
                yield "says", block.get("text") or ""
            elif kind == "tool_use":
                if block["name"].startswith("mcp__"):
                    game_calls.add(block["id"])
                yield from _wrote(block["name"], block.get("input") or {})
            elif kind == "tool_result" and block.get("tool_use_id") in game_calls:
                yield "result", _text(block.get("content"))


def _codex(entries: Iterator[Message]) -> Iterator[Event]:
    for entry in entries:
        item = entry.get("item") or {}
        if entry.get("type") != "item.completed":
            continue
        if item.get("type") == "reasoning":
            yield "thinks", item.get("text") or ""
        elif item.get("type") == "agent_message":
            yield "says", item.get("text") or ""
        elif item.get("type") == "file_change":  # the log has the names of the files, not what is in them
            yield "writes", ", ".join(Path(c.get("path") or "").name for c in item.get("changes") or [])
        elif item.get("type") == "mcp_tool_call":
            yield "result", _text((item.get("result") or {}).get("content"))


def _pi(entries: Iterator[Message]) -> Iterator[Event]:
    for entry in entries:
        message = entry.get("message") or {}
        if entry.get("type") == "compaction_end" and entry.get("result"):
            yield "note", "The harness summarized the conversation here."
        elif entry.get("type") == "tool_execution_end" and entry.get("toolName", "").lower() != "read":
            yield "result", _text((entry.get("result") or {}).get("content"))
        elif entry.get("type") == "message_end" and message.get("role") == "assistant":
            for block in message.get("content") or []:
                if block.get("type") == "thinking":
                    yield "thinks", block.get("thinking") or ""
                elif block.get("type") == "text":
                    yield "says", block.get("text") or ""
                elif block.get("type") == "toolCall":
                    yield from _wrote(block["name"], block.get("arguments") or {})
