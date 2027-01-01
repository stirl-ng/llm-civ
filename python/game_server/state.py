"""State model: what the server knows from pushed events. It is the only cache.

State comes from events, never from the heartbeat (D15): a turn number taken
from a heartbeat hides a missing turn_start.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

Message = dict[str, Any]

HISTORY = 200


@dataclass
class PlayerState:
    """One seat that an agent can play."""

    active_turn: Optional[int] = None  # the turn now in progress, None between turns
    ended_turn: Optional[int] = None  # the last turn that the game accepted an end for
    new_events: list[Message] = field(default_factory=list)  # not shown to the agent yet
    history: deque[Message] = field(default_factory=lambda: deque(maxlen=HISTORY))
    cancelled: Optional[Message] = None  # set when the game took the last end of turn back


class GameState:
    def __init__(self) -> None:
        self.connected = False
        self.game_id: Optional[int] = None
        self.game_start: Optional[Message] = None
        self.game_over: Optional[Message] = None
        self.default_player: Optional[int] = None
        self._players: dict[int, PlayerState] = {}
        self._changed = asyncio.Event()

    def player(self, player_id: int) -> PlayerState:
        return self._players.setdefault(player_id, PlayerState())

    async def wait_change(self, timeout: float) -> None:
        """Return after the next change, or after `timeout` seconds."""
        event = self._changed
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except asyncio.TimeoutError:
            pass

    def on_disconnect(self) -> None:
        self.connected = False
        self._notify()

    def on_message(self, message: Message) -> None:
        handler = getattr(self, f"_on_{message.get('type')}", None)
        if handler:
            handler(message)
            self._notify()

    def _notify(self) -> None:
        self._changed.set()
        self._changed = asyncio.Event()

    # --- Connection and turns ---------------------------------------------

    def _on_hello(self, m: Message) -> None:
        self.connected = True
        if m.get("game_id") != self.game_id:
            self.game_id = m.get("game_id")
            self.game_start = None
            self.game_over = None
            self.default_player = None
            self._players.clear()
        player_id = m.get("player_id")
        if player_id is None or player_id < 0:
            return
        if self.default_player is None:
            self.default_player = player_id
        # A turn may have started or ended while the game was not connected.
        player = self.player(player_id)
        if m.get("turn_active"):
            player.active_turn = m["turn"]
            if player.ended_turn is not None and player.ended_turn >= m["turn"]:
                # An older save was loaded, so a wait for the turn after ended_turn is over too.
                player.ended_turn = None
        else:
            player.active_turn = None

    def _on_turn_start(self, m: Message) -> None:
        if self.default_player is None:
            self.default_player = m["player_id"]
        player = self.player(m["player_id"])
        player.active_turn = m["turn"]
        player.cancelled = None

    def _on_turn_end_ack(self, m: Message) -> None:
        player = self.player(m["player_id"])
        player.active_turn = None
        player.ended_turn = m["turn"]
        player.cancelled = None

    _on_force_end_turn_ack = _on_turn_end_ack

    def _on_turn_end_cancelled(self, m: Message) -> None:
        """The engine accepted an end of turn and then took it back (STI-22)."""
        player_id = m.get("player_id", self.default_player)
        if player_id is None:
            return
        player = self.player(player_id)
        turn = m.get("turn", player.ended_turn)
        if player.active_turn is None:
            player.active_turn = turn
            player.ended_turn = None
            player.cancelled = m

    def _on_game_start(self, m: Message) -> None:
        self.game_start = m

    def _on_game_over(self, m: Message) -> None:
        self.game_over = m

    # --- Events for the agent ---------------------------------------------

    def _add_event(self, player_id: Optional[int], m: Message) -> None:
        if player_id is None:
            return
        player = self.player(player_id)
        player.new_events.append(m)
        player.history.append(m)

    def _on_notification(self, m: Message) -> None:
        self._add_event(m.get("player_id"), m)

    _on_popup_choice_needed = _on_notification

    def _on_warning(self, m: Message) -> None:
        self._add_event(m.get("player_id", self.default_player), m)

    _on_territory_war_warning = _on_warning
    _on_declare_war_warning = _on_warning

    def _on_diplomatic_message(self, m: Message) -> None:
        # `player` is the leader who speaks. The listener is the active seat.
        active = [pid for pid, p in self._players.items() if p.active_turn is not None]
        self._add_event(active[0] if len(active) == 1 else self.default_player, m)

    _on_diplomatic_expired = _on_diplomatic_message

    def _on_tech_researched(self, m: Message) -> None:
        # The DLL sends this for every civ. A human sees only their own.
        if m.get("player") in self._players:
            self._add_event(m["player"], m)
