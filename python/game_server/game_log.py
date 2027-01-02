"""Per-game JSONL log, in the v1 file format, so the log tools keep working."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"


class GameLog:
    def __init__(self, game_id: Callable[[], Optional[int]], log_dir: Path = LOG_DIR):
        self._game_id = game_id
        self._dir = log_dir
        self._dir.mkdir(parents=True, exist_ok=True)

    def path(self, game_id: Optional[int] = None) -> Path:
        return self._dir / f"game_{game_id or self._game_id()}.jsonl"

    def write(self, direction: str, message: dict[str, Any]) -> None:
        # hello arrives before the state model knows the game.
        game_id = message.get("game_id") or self._game_id()
        entry = {"timestamp": datetime.now().isoformat(), "direction": direction, "game_id": game_id, **message}
        with open(self.path(game_id), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
