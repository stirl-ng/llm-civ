"""Model, tools, tokens and cost from what each harness prints (agent_*.jsonl)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional


@dataclass
class Usage:
    model: Optional[str] = None
    tools: list[str] = field(default_factory=list)
    tool_calls: int = 0
    tool_errors: int = 0
    input_tokens: int = 0  # with the cached ones
    output_tokens: int = 0
    cost: Optional[float] = None  # US dollars at API prices, when the harness says so
    exact: bool = True  # False: a session was cut off before it reported, or its totals may overlap


def read_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """The JSON objects of a log. A run that was killed can leave half a line, so bad lines are skipped."""
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                yield entry


def read_sessions(paths: list[Path], harness: Optional[str]) -> Usage:
    total = Usage()
    read = {"claude": _claude, "codex": _codex, "pi": _pi}.get(harness or "")
    if read is None:
        return total
    for path in paths:
        read(list(read_jsonl(path)), total)
    return total


def _add_cost(total: Usage, cost: Optional[float]) -> None:
    if cost is not None:
        total.cost = (total.cost or 0) + cost


def _claude(entries: list[dict[str, Any]], total: Usage) -> None:
    messages: dict[str, dict[str, Any]] = {}
    result = None
    for entry in entries:
        kind = entry.get("type")
        if kind == "system" and entry.get("subtype") == "init":
            total.model = entry.get("model") or total.model
            total.tools = entry.get("tools") or total.tools
        elif kind == "assistant":
            message = entry.get("message") or {}
            # One reply comes as several lines, each with the usage of the whole reply.
            messages[message.get("id", "")] = message.get("usage") or {}
            total.tool_calls += sum(c.get("type") == "tool_use" for c in _blocks(message))
        elif kind == "user":
            total.tool_errors += sum(bool(c.get("is_error")) for c in _blocks(entry.get("message") or {}))
        elif kind == "result":
            result = entry
    usages = [result.get("usage") or {}] if result else list(messages.values())
    if result is None:
        total.exact = False
    for usage in usages:
        total.input_tokens += sum(
            usage.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        )
        total.output_tokens += usage.get("output_tokens") or 0
    _add_cost(total, result.get("total_cost_usd") if result else None)


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    content = message.get("content")
    return [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []


def _codex(entries: list[dict[str, Any]], total: Usage) -> None:
    usage = None
    for entry in entries:
        if entry.get("type") == "item.completed":
            item = entry.get("item") or {}
            if item.get("type") == "mcp_tool_call":
                total.tool_calls += 1
                total.tool_errors += item.get("status") == "failed"
        elif entry.get("type") == "turn.completed":
            usage = entry.get("usage") or {}
    # A later session continues the same thread, and its totals may count the thread from the start.
    if usage is None or total.input_tokens:
        total.exact = False
    if usage:
        total.input_tokens += usage.get("input_tokens") or 0
        total.output_tokens += usage.get("output_tokens") or 0


def _pi(entries: list[dict[str, Any]], total: Usage) -> None:
    for entry in entries:
        kind = entry.get("type")
        if kind == "tool_execution_end":
            total.tool_calls += 1
            total.tool_errors += bool(entry.get("isError"))
        elif kind == "message_end" and (entry.get("message") or {}).get("role") == "assistant":
            message = entry["message"]
            usage = message.get("usage") or {}
            total.model = message.get("model") or total.model
            total.input_tokens += sum(usage.get(k) or 0 for k in ("input", "cacheRead", "cacheWrite"))
            total.output_tokens += usage.get("output") or 0
            _add_cost(total, (usage.get("cost") or {}).get("total"))
