"""Starts and stops Civ V, with the mod on and a game loaded, without a click."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

APP_ID = "8930"
SCRIPT = "LlmCiv.lua"
PROCESS = re.compile(r"^CivilizationV\w*\.exe$", re.IGNORECASE)
MARKER = "LLMCIV "


class CivError(Exception):
    """Civ V could not be started."""


@dataclass
class NewGame:
    """Settings of a new game. Names are keys of the game database."""

    world: str = "WORLDSIZE_DUEL"
    speed: str = "GAMESPEED_QUICK"
    difficulty: str = "HANDICAP_PRINCE"
    players: int = 2
    city_states: int = 2
    civ: Optional[str] = None  # None: random
    map: Optional[str] = None  # name of a map script, such as Pangaea; None: what the game picks


def lua_table(values: dict[str, Any]) -> str:
    def lua(value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

    return "{ " + ", ".join(f"{k} = {lua(v)}" for k, v in values.items() if v is not None) + " }"


def build_script(settings: dict[str, Any]) -> str:
    template = (Path(__file__).parent / "automation.lua").read_text(encoding="utf-8")
    return template.replace("--[[SETTINGS]] {}", lua_table(settings), 1)


class Civ:
    """One Civ V process at a time. It only ever stops a process it started."""

    def __init__(self, install: Path, user_dir: Path, port: int):
        self.install = install
        self.user_dir = user_dir
        self.port = port
        self._pids: set[int] = set()

    def start(self, settings: dict[str, Any]) -> None:
        if running := self._running():
            raise CivError(f"Civ V is already running (process {sorted(running)}). Close it first.")
        exe = self.install / "CivilizationV_DX11.exe"
        if not exe.exists():
            raise CivError(f"{exe} does not exist. Give the Civ V folder with --civ.")
        # Without this file Steam starts the game a second time, and drops the arguments.
        app_id = self.install / "steam_appid.txt"
        if not app_id.exists():
            app_id.write_text(APP_ID)
        folder = self.install / "Assets" / "Automation"
        folder.mkdir(exist_ok=True)
        (folder / SCRIPT).write_text(build_script(settings), encoding="utf-8")
        subprocess.Popen(
            [str(exe), "-Automation", SCRIPT],
            cwd=self.install,
            env={**os.environ, "CIV_LLM_PORT": str(self.port)},
        )
        logger.info("Started Civ V: %s", settings)

    def running(self) -> bool:
        """Whether the game is up. start() made sure that every Civ V process is ours."""
        self._pids = self._running()
        return bool(self._pids)

    async def stop(self) -> None:
        self.running()
        for pid in self._pids:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        for _ in range(30):
            if not self._running():
                return
            await asyncio.sleep(1)
        raise CivError("Civ V does not close.")

    @staticmethod
    def _running() -> set[int]:
        output = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        rows = (line.strip('"').split('","') for line in output.splitlines())
        return {int(row[1]) for row in rows if len(row) > 1 and PROCESS.match(row[0])}

    # --- Files -------------------------------------------------------------

    def startup_log(self) -> list[str]:
        """What the automation script printed in this launch. Civ V starts Lua.log anew each time."""
        path = self.user_dir / "Logs" / "Lua.log"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return [line.split(MARKER, 1)[1] for line in lines if MARKER in line]

    def latest_save(self, since: float) -> Optional[Path]:
        """The newest modded save or autosave written after `since`."""
        folder = self.user_dir / "ModdedSaves" / "single"
        saves = [(p.stat().st_mtime, p) for p in folder.rglob("*.Civ5Save")]
        recent = [save for save in saves if save[0] > since]
        return max(recent)[1] if recent else None


def find_install() -> Path:
    """The Civ V folder in one of Steam's libraries."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    text = (steam / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8")
    for library in re.findall(r'"path"\s+"([^"]+)"', text):
        folder = Path(library.replace("\\\\", "\\")) / "steamapps" / "common" / "Sid Meier's Civilization V"
        if folder.exists():
            return folder
    raise CivError("Civ V is in none of the Steam libraries. Give its folder with --civ.")


def find_user_dir() -> Path:
    """Documents/My Games/Sid Meier's Civilization 5. Documents can be inside OneDrive."""
    import ctypes.wintypes

    buffer = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
    ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer)
    return Path(buffer.value) / "My Games" / "Sid Meier's Civilization 5"
