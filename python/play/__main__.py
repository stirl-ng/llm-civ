"""python -m play: start Civ V and let an agent play a whole game."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from .civ import Civ, NewGame, find_install, find_user_dir
from .driver import Options, Run
from .harness import HARNESSES
from .player import load, names


def main() -> int:
    defaults = NewGame()
    parser = argparse.ArgumentParser(prog="play", description=__doc__)
    parser.add_argument("--player", default="sonnet", help=f"who plays: a YAML file, or one of {', '.join(names())}")
    parser.add_argument("--harness", choices=HARNESSES, help="instead of the player's own, like the next three")
    parser.add_argument("--provider")
    parser.add_argument("--model")
    parser.add_argument("--effort")
    parser.add_argument("--save", help="modded save to load, such as dlltest_base.Civ5Save (default: a new game)")
    parser.add_argument("--stop-at-turn", type=int, help="end the run at this turn")
    parser.add_argument(
        "--stop-below-benchmarks", action="store_true",
        help="end a test run that still falls short 10 turns after it first did",
    )
    parser.add_argument("--world", default=defaults.world)
    parser.add_argument("--speed", default=defaults.speed)
    parser.add_argument("--difficulty", default=defaults.difficulty)
    parser.add_argument("--players", type=int, default=defaults.players)
    parser.add_argument("--city-states", type=int, default=defaults.city_states)
    parser.add_argument("--civ", help="civilization to play, such as CIVILIZATION_ROME (default: random)")
    parser.add_argument("--map", help="map script, such as Pangaea or Continents (default: what the game picks)")
    parser.add_argument("--without", nargs="+", default=[], metavar="TOOL", help="game tools the agent does not get")
    parser.add_argument("--tool-set", help="name of this set of tools in the results, needed with --without")
    parser.add_argument("--install", type=Path, help="Civ V folder (default: found through Steam)")
    parser.add_argument("--game-port", type=int, default=8770)
    parser.add_argument("--mcp-port", type=int, default=8771)
    # Outside the repository: a harness also reads the instruction files of the folders above its own.
    parser.add_argument("--runs", type=Path, default=Path.home() / "llm-civ-runs", help="where results go")
    args = parser.parse_args()
    try:
        player = load(
            args.player, harness=args.harness, provider=args.provider, model=args.model, effort=args.effort,
            tool_set=args.tool_set, without=args.without or None,
        )
    except ValueError as e:
        parser.error(str(e))

    options = Options(
        player=player, save=args.save, stop_at_turn=args.stop_at_turn,
        stop_below_benchmarks=args.stop_below_benchmarks,
        game_port=args.game_port, mcp_port=args.mcp_port,
        new_game=NewGame(
            args.world, args.speed, args.difficulty, args.players, args.city_states, args.civ, args.map
        ),
    )
    folder = args.runs / f"{datetime.now():%Y%m%d-%H%M%S}-{player.name}"
    folder.mkdir(parents=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(folder / "run.log", encoding="utf-8")],
    )
    civ = Civ(args.install or find_install(), find_user_dir(), args.game_port)
    result = asyncio.run(Run(options, folder, civ).play())
    print(json.dumps({k: result[k] for k in ("outcome", "reason", "turn", "hours")}, indent=2))
    print(f"Files: {folder}")
    return 0 if result["outcome"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
