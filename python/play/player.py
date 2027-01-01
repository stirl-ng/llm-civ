"""Who plays: one short YAML file in players/ for each player, so that swapping a part is a one-line edit."""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Optional

import yaml

FOLDER = Path(__file__).parent / "players"


@dataclass(frozen=True)
class Player:
    name: str
    harness: str  # claude, codex or pi: the program that runs the loop
    model: Optional[str] = None  # None: the harness's own default
    provider: Optional[str] = None  # who serves the model. None: the harness's own
    base_url: Optional[str] = None  # codex only: the address of a provider that it does not know
    key_env: Optional[str] = None  # codex only: the name of the variable with that provider's key, never the key
    effort: Optional[str] = None  # None: the harness's own default, which an update can change
    context: Optional[int] = None  # tokens of conversation before the harness summarizes it
    model_window: Optional[int] = None  # pi only, needed with context: all the tokens that the model takes
    prompt: str = "game"  # "game": only our instructions. "harness": ours on top of the harness's own
    tool_set: str = "all"  # the name of this set of tools in the results
    without: tuple[str, ...] = ()  # game tools that the player does not get

    def __post_init__(self) -> None:
        problem = self._problem()
        if problem:
            raise ValueError(f"player {self.name}: {problem}")

    def _problem(self) -> Optional[str]:
        if self.prompt not in ("game", "harness"):
            return "prompt is game or harness"
        if bool(self.without) != (self.tool_set != "all"):
            return "without and tool_set go together"
        if self.harness == "claude" and self.provider not in (None, "anthropic"):
            return "Claude Code plays only Claude models. Use pi for another provider"
        if self.harness == "codex" and self.provider not in (None, "openai") and not self.base_url:
            return "codex needs base_url for a provider other than openai"
        if self.harness != "codex" and (self.base_url or self.key_env):
            return "base_url and key_env are for codex. Pi reads other providers from its models.json"
        if self.harness == "pi" and not (self.provider and self.model):
            return "pi needs a provider and a model. Its own default can be anything"
        if self.harness == "pi" and self.context and (self.model_window or 0) <= self.context:
            return "pi needs model_window, larger than context"
        return None


def load(name: str, **changes: Any) -> Player:
    """The player in players/NAME.yaml, or in a file anywhere. Changes that are None are left out."""
    path = Path(name) if name.endswith((".yaml", ".yml")) else FOLDER / f"{name}.yaml"
    if not path.exists():
        raise ValueError(f"no player {name}. There are: {', '.join(names())}")
    settings = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    settings.update({k: v for k, v in changes.items() if v is not None})
    settings["without"] = tuple(settings.get("without") or ())
    unknown = set(settings) - {f.name for f in fields(Player)}
    if unknown or "harness" not in settings:
        raise ValueError(f"player {name}: " + (f"unknown settings {sorted(unknown)}" if unknown else "no harness"))
    return Player(**{"name": path.stem, **settings})


def names() -> list[str]:
    return sorted(p.stem for p in FOLDER.glob("*.yaml"))
