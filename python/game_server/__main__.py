"""python -m game_server"""

from __future__ import annotations

import argparse
import asyncio
import logging

from .bridge import DEFAULT_PORT
from .server import GameServer, build_mcp


async def run(args: argparse.Namespace) -> None:
    game = GameServer(player_id=args.player, turn_wait=args.turn_wait)
    await game.bridge.start("127.0.0.1", args.game_port)
    try:
        # A turn can stay open for a long time, so sessions do not expire.
        await build_mcp(game).run_streamable_http_async(
            host="127.0.0.1", port=args.mcp_port, session_idle_timeout=None
        )
    finally:
        await game.bridge.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="game_server", description="Civ V Game Server (v2)")
    parser.add_argument("--game-port", type=int, default=DEFAULT_PORT, help="TCP port the DLL connects to")
    parser.add_argument("--mcp-port", type=int, default=8771, help="port for http://127.0.0.1:PORT/mcp")
    parser.add_argument("--player", type=int, help="player ID to play (default: the active seat when the game connects)")
    parser.add_argument(
        "--turn-wait", type=float, default=600.0,
        help="seconds that end_turn waits for the next turn before it hands control back",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
