"""Stands in for the Civ V DLL: speaks protocol v2 over TCP and answers reads
with the replies recorded from a real game (dlltest/snapshots/base)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

SNAPSHOTS = Path(__file__).resolve().parents[2] / "dlltest" / "snapshots" / "base"
GAME_ID = 696192423

Message = dict[str, Any]


class FakeDll:
    def __init__(self, port: int, turn: int = 12):
        self.port = port
        self.turn = turn
        self.active = True
        self.received: list[Message] = []
        self.replies: dict[str, Any] = {}  # message type -> reply, or a function of the request
        # Not in the recordings yet, and every briefing reads it.
        self.replies["get_foreign_presence"] = {
            "type": "get_foreign_presence_result", "map_width": 80, "units": [], "cities": [],
        }
        self.auto_next_turn = True
        self.game_start: Message = {}  # sent after the hello if it is set

    async def connect(self, protocol: int = 2) -> Message:
        self._reader, self._writer = await asyncio.open_connection("127.0.0.1", self.port)
        await self.push(
            type="hello", protocol=protocol, game_id=GAME_ID, player_id=0, turn=self.turn, turn_active=self.active
        )
        ack = json.loads(await self._reader.readline())
        if ack["type"] == "hello_ack":
            self._task = asyncio.create_task(self._answer())
            if self.game_start:
                await self.push(type="game_start", game_id=GAME_ID, player_id=0, turn=self.turn, **self.game_start)
        return ack

    async def close(self) -> None:
        self._writer.close()
        self._task.cancel()

    async def push(self, **message: Any) -> None:
        self._writer.write(json.dumps(message).encode() + b"\n")
        await self._writer.drain()

    async def start_turn(self, turn: int) -> None:
        self.turn, self.active = turn, True
        await self.push(type="turn_start", game_id=GAME_ID, player_id=0, turn=turn, blockers=[])

    async def _answer(self) -> None:
        while line := await self._reader.readline():
            request = json.loads(line)
            self.received.append(request)
            reply = self._reply(request)
            if reply is None:
                continue
            await self.push(**{**reply, "request_id": request["request_id"]})
            if reply["type"] in ("turn_end_ack", "force_end_turn_ack"):
                self.active = False
                if self.auto_next_turn:
                    await self.start_turn(self.turn + 1)

    def _reply(self, request: Message) -> Message | None:
        kind = request["type"]
        if kind in self.replies:
            reply = self.replies[kind]
            return reply(request) if callable(reply) else reply
        if kind in ("end_turn", "force_end_turn"):
            ack = "turn_end_ack" if kind == "end_turn" else "force_end_turn_ack"
            return {"type": ack, "turn": self.turn, "player_id": 0}
        for name in (kind, f"{kind}_{request.get('unit_id', request.get('city_id'))}"):
            path = SNAPSHOTS / f"{name}.json"
            if path.exists():
                return json.loads(path.read_text())
        return {"type": f"{kind}_result", "success": True}
