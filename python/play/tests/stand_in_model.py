"""Stands in for a model provider: speaks Anthropic Messages and OpenAI Responses.

It plays by rote, so a test costs nothing: read the briefing, then end each turn with the code from the newest
briefing. It keeps every request, which shows what a harness really sends.
"""

from __future__ import annotations

import gzip
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

Json = dict[str, Any]
SCRIPT = "exec"  # the tool of Codex that runs JavaScript, which calls the other tools
THOUGHT = "The warrior should look north."  # sent only when the harness asks for readable thinking, as the APIs do
CODE = re.compile(r'turn=(\d+), code=\W*(\w+)')


class StandInModel(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, stop_on_turn: Optional[int] = None, tokens: int = 10, look: bool = False):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests: list[Json] = []
        self.stop_on_turn = stop_on_turn  # stop once, on this turn, like a model that thinks it is done
        self.tokens = tokens  # how long it says, once, that the conversation is
        self.look = look  # ask for one picture of the map before it ends a turn
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def played(self) -> list[Json]:
        """The requests that offer the game, without the side jobs of a harness such as titles and summaries."""
        return [r for r in self.requests if game_tools(r)]

    def next_call(self, request: Json) -> Optional[tuple[str, Json]]:
        text = json.dumps(request.get("messages") or request.get("input") or "")
        if not game_tools(request) or "The game is over (turn" in text:
            return None
        codes = CODE.findall(text)
        if not codes:
            return "get_briefing", {}
        if self.look:
            self.look = False
            return "get_map_image", {"x": 50, "y": 17, "radius": 2}
        turn, code = codes[-1]
        if int(turn) == self.stop_on_turn:
            self.stop_on_turn = None
            return None
        return "end_turn", {"turn": int(turn), "code": code}


def tools(request: Json) -> list[tuple[Optional[str], str]]:
    """(namespace, name) of each tool. Codex puts the tools of an MCP server in a namespace.

    Newer GPT models get their tools inside the conversation, and in Codex as functions for a script (SCRIPT).
    """
    offered = list(request.get("tools") or [])
    for item in request.get("input") or []:
        if item.get("type") == "additional_tools":
            offered += item["tools"]
    found: list[tuple[Optional[str], str]] = []
    for tool in offered:
        for space, inner in [(tool["name"], t) for t in tool["tools"]] if tool.get("type") == "namespace" else [(None, tool)]:
            if inner.get("type") == "custom" and inner["name"] == SCRIPT:
                found += [(SCRIPT, name) for name in re.findall(r"^### `(\w+)`", inner["description"], re.M)]
            found.append((space, inner.get("name") or inner.get("type", "")))
    return found


def game_tools(request: Json) -> list[tuple[Optional[str], str]]:
    return [(space, name) for space, name in tools(request) if "civ5" in f"{space} {name}"]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StandInModel

    def log_message(self, *args: Any) -> None:
        pass

    def do_HEAD(self) -> None:
        self._send("", "application/json")

    def do_GET(self) -> None:
        self._send('{"data": [], "models": []}', "application/json")

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        if self.headers.get("content-encoding") == "gzip":
            body = gzip.decompress(body)
        request = json.loads(body)
        if "count_tokens" in self.path:
            return self._send('{"input_tokens": 10}', "application/json")
        self.server.requests.append(request)
        # Not on every reply, or a harness would summarize without end.
        self.tokens = self.server.tokens if len(self.server.played()) == 2 else 10
        call = self.server.next_call(request)
        space = name = None
        if call:
            space, briefing = next(t for t in game_tools(request) if t[1].endswith("get_briefing"))
            name = briefing.removesuffix("get_briefing") + call[0]
        reply = self._messages if "/messages" in self.path else self._responses
        reply(request, space, name, call[1] if call else {})

    def _send(self, body: str, kind: str) -> None:
        data = body.encode()
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, *events: Json) -> None:
        self._send("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")

    def _messages(self, request: Json, _space: Optional[str], name: Optional[str], args: Json) -> None:
        if name:
            block = {"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex}", "name": name, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(args)}
        else:
            block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "Done."}
        stop = "tool_use" if name else "end_turn"
        usage = {"input_tokens": self.tokens, "output_tokens": 5}
        message = {
            "id": f"msg_{uuid.uuid4().hex}", "type": "message", "role": "assistant", "model": request["model"],
            "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage,
        }
        if not request.get("stream"):
            text = [{"type": "text", "text": "Done."}]
            return self._send(json.dumps({**message, "content": text, "stop_reason": "end_turn"}), "application/json")
        shown = (request.get("thinking") or {}).get("display") == "summarized"
        self._stream(
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": THOUGHT if shown else ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "c2ln"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": block},
            {"type": "content_block_delta", "index": 1, "delta": delta},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}},
            {"type": "message_stop"},
        )

    def _responses(self, request: Json, space: Optional[str], name: Optional[str], args: Json) -> None:
        if space == SCRIPT:
            item = {
                "type": "custom_tool_call", "id": f"ctc_{uuid.uuid4().hex}", "call_id": f"call_{uuid.uuid4().hex}",
                "namespace": "functions", "name": SCRIPT, "status": "completed",
                "input": f"const r = await tools.{name}({json.dumps(args)}); "
                         "for (const c of r.content) c.type === 'image' ? image(c) : text(c.text);",
            }
        elif name:
            item = {
                "type": "function_call", "id": f"fc_{uuid.uuid4().hex}", "call_id": f"call_{uuid.uuid4().hex}",
                "name": name, "arguments": json.dumps(args), "status": "completed",
                **({"namespace": space} if space else {}),
            }
        else:
            item = {
                "type": "message", "id": f"msg_{uuid.uuid4().hex}", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "Done.", "annotations": []}],
            }
        shown = (request.get("reasoning") or {}).get("summary") not in (None, "none")
        thinking = {
            "type": "reasoning", "id": f"rs_{uuid.uuid4().hex}", "encrypted_content": "c2ln",
            "summary": [{"type": "summary_text", "text": THOUGHT}] if shown else [],
        }
        response = {
            "id": f"resp_{uuid.uuid4().hex}", "object": "response", "model": request.get("model"), "output": [thinking, item],
            "status": "completed",
            "usage": {
                "input_tokens": self.tokens, "input_tokens_details": {"cached_tokens": 0},
                "output_tokens": 5, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": self.tokens + 5,
            },
        }
        self._stream(
            {"type": "response.created", "response": {**response, "status": "in_progress", "output": []}},
            {"type": "response.output_item.added", "output_index": 0, "item": {**thinking, "summary": []}},
            {"type": "response.output_item.done", "output_index": 0, "item": thinking},
            {"type": "response.output_item.added", "output_index": 1, "item": item},
            {"type": "response.output_item.done", "output_index": 1, "item": item},
            {"type": "response.completed", "response": response},
        )
