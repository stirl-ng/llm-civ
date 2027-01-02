"""The MCP server: tools that an agent uses to play one seat of one game.

Each tool is defined once, here. Clients read the schemas from tools/list.
"""

from __future__ import annotations

import asyncio
import functools
import json
import secrets
import time
from typing import Any, Literal, Optional

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from . import views
from .bridge import Bridge, BridgeError, Message
from .game_log import LOG_DIR, GameLog
from .state import GameState, PlayerState

# How often a waiting end_turn reports progress, so clients that reset their
# tool timeout on progress keep waiting.
PROGRESS_SECONDS = 15.0
# Agents send several calls in one message, and some harnesses send those over
# separate connections. The end of the turn lets the others arrive first.
END_TURN_DELAY = 0.1

INSTRUCTIONS = """\
You are playing one civilization in a live game of Civilization V.
get_briefing shows the current turn. Look around with the get_* tools, act, then call end_turn.
end_turn waits while the other civilizations move, then returns the briefing for your next turn.
It needs the code at the end of the briefing, so a turn cannot end before you have seen it.
Every ID you need (units, cities, technologies, buildings) is printed next to its name in the views.\
"""

UnitOrder = Literal[
    "skip", "sleep", "fortify", "alert", "heal", "pillage", "auto_explore", "found_city", "delete"
]
OrderType = Literal["unit", "building", "project", "process"]
ORDER_TYPES = {"unit": 0, "building": 1, "project": 2, "process": 3}


class GameServer:
    """Joins the bridge, the state model and the views for one player."""

    def __init__(self, player_id: Optional[int] = None, turn_wait: float = 600.0, log_dir=LOG_DIR):
        self.state = GameState()
        self.log = GameLog(lambda: self.state.game_id, log_dir)
        self.bridge = Bridge(self.state.on_message, self.state.on_disconnect, self.log.write)
        self._player_id = player_id
        self.turn_wait = turn_wait
        self.stop_at_turn: Optional[int] = None  # the run ends here, before the game does
        self.closed: Optional[str] = None  # set to end the run now; the agent reads it
        self._turn_code = (-1, "")
        self._calls = asyncio.Lock()

    @property
    def player_id(self) -> int:
        player_id = self._player_id if self._player_id is not None else self.state.default_player
        if player_id is None:
            raise ToolError("No game is loaded yet. Start Civ V, load a game, then call wait_for_turn.")
        return player_id

    @property
    def player(self) -> PlayerState:
        return self.state.player(self.player_id)

    def over(self) -> Optional[str]:
        """What to tell the agent when there is nothing left to play, else None."""
        if self.state.game_over:
            return self.result()
        if self.closed:
            return self.closed
        if self.stop_at_turn is not None and self.state.default_player is not None:
            turn = self.player.active_turn
            if turn is not None and turn >= self.stop_at_turn:
                return f"This run stops at turn {turn}, so your part is done. There is nothing more to play."
        return None

    def turn_code(self, turn: int) -> str:
        """Shown only in the briefing of this turn, and needed to end it.

        Agents send several end_turn calls in one message. Without the code, each
        of them ends a turn that the agent has not seen.
        """
        if self._turn_code[0] != turn:
            self._turn_code = (turn, secrets.token_hex(2))
        return self._turn_code[1]

    def in_order(self, fn, last: bool = False):
        """Run one tool call at a time, in the order of arrival, as a person's clicks do."""
        @functools.wraps(fn)
        async def ordered(*args, **kwargs):
            if last:
                await asyncio.sleep(END_TURN_DELAY)
            async with self._calls:  # first come, first served
                return await fn(*args, **kwargs)
        return ordered

    # --- Commands ----------------------------------------------------------

    async def ask(self, type_: str, **args: Any) -> Message:
        """Send a command. Raise ToolError when the game refuses it."""
        message = {"type": type_, **{k: v for k, v in args.items() if v is not None}}
        try:
            reply = await self.bridge.request(message)
        except BridgeError as e:
            raise ToolError(str(e)) from e
        if reply.get("type") == "error":
            raise ToolError(f"{reply.get('code')}: {reply.get('message')}")
        if reply.get("success") is False:
            error = reply.get("error") or {}
            raise ToolError(f"{error.get('code')}: {error.get('message')}")
        return reply

    async def act(self, type_: str, **args: Any) -> str:
        """Run a command that changes the game, and report what came of it."""
        self.require_turn()
        reply = await self.ask(type_, **args)
        hidden = {"type", "request_id", "session_id", "game_id", "success"}
        result = {k: v for k, v in reply.items() if k not in hidden}
        return self.with_events(f"Done. {json.dumps(result)}" if result else "Done.")

    def require_turn(self) -> None:
        if over := self.over():
            raise ToolError(over)
        if self.player.active_turn is None:
            raise ToolError("It is not your turn. Call wait_for_turn.")

    def with_events(self, text: str) -> str:
        """Append what happened since the agent last looked."""
        new = self.take_events()
        return f"{text}\n\nSince your last call:\n{views.events(new)}" if new else text

    def take_events(self) -> list[Message]:
        new, self.player.new_events = self.player.new_events, []
        return new

    # --- Turns -------------------------------------------------------------

    def result(self) -> str:
        return views.game_over(self.state.game_over, self.player_id)

    async def briefing(self) -> str:
        if over := self.over():
            return over
        turn = self.player.active_turn
        if turn is None:
            raise ToolError("It is not your turn. Call wait_for_turn.")
        pid = self.player_id
        status = await self.ask("get_player_status", player_id=pid)
        cities = await self.ask("get_cities", player_id=pid)
        units = await self.ask("get_units", player_id=pid)
        techs = await self.ask("get_available_techs", player_id=pid)
        blockers = await self.ask("get_turn_blockers", player_id=pid)
        # Take the events last: if a read fails, they stay for the next call.
        text = views.briefing(turn, self.take_events(), status, cities, units, techs, blockers)
        return f'{text}\n\nTo end this turn: turn={turn}, code="{self.turn_code(turn)}"'

    async def wait_for_turn(self, ctx: Context, after: Optional[int] = None) -> str:
        """Wait until this player has a turn later than `after`, then brief them."""
        start = time.monotonic()
        while True:
            if over := self.over():
                return over
            if self._player_id is not None or self.state.default_player is not None:
                player = self.player
                if player.cancelled:
                    cancelled, player.cancelled = player.cancelled, None
                    details = {k: v for k, v in cancelled.items() if k not in ("type", "game_id", "session_id")}
                    raise ToolError(f"The game took the end of your turn back: {json.dumps(details)}")
                turn = player.active_turn
                if self.state.connected and turn is not None and (
                    after is None or turn > after or player.ended_turn is None
                ):
                    return await self.briefing()
            waited = time.monotonic() - start
            if waited >= self.turn_wait:
                why = "The other civilizations are still moving" if self.state.connected else "The game is not connected"
                return f"{why} after {waited:.0f}s. Your next turn has not started. Call wait_for_turn to keep waiting."
            await self.state.wait_change(min(PROGRESS_SECONDS, self.turn_wait - waited))
            await ctx.report_progress(time.monotonic() - start, message="Waiting for your next turn")

    async def end_turn(self, ctx: Context, turn: int, code: str, force: bool) -> str:
        if over := self.over():
            return over
        player = self.player
        if player.active_turn is None:
            if player.ended_turn == turn:  # a repeat, after the client gave up waiting
                return await self.wait_for_turn(ctx, after=turn)
            raise ToolError("It is not your turn. Call wait_for_turn.")
        if player.active_turn != turn:
            return f"It is now turn {player.active_turn}, not {turn}. Nothing was ended.\n\n{await self.briefing()}"
        if code != self.turn_code(turn):
            raise ToolError(
                f"Turn {turn} was not ended: this is not its code. The code is at the end of the turn's briefing. "
                "If you have not seen that briefing, call get_briefing."
            )
        try:
            reply = await self.bridge.request({"type": "force_end_turn" if force else "end_turn", "turn": turn})
        except BridgeError as e:
            raise ToolError(str(e)) from e
        if reply["type"] == "error":
            if reply.get("code") != "TURN_ALREADY_ENDED":
                raise ToolError(self.with_events(await self._refusal(reply)))
            player.active_turn, player.ended_turn = None, turn
        return await self.wait_for_turn(ctx, after=turn)

    async def _refusal(self, reply: Message) -> str:
        text = f"The turn did not end. {reply.get('code')}: {reply.get('message')}"
        try:
            blockers = await self.ask("get_turn_blockers", player_id=self.player_id)
        except ToolError:
            return text
        return f"{text}\nTo settle first:\n{views.blockers(blockers)}"


def build_mcp(game: GameServer) -> MCPServer:
    mcp = MCPServer("civ5", instructions=INSTRUCTIONS)

    def tool(fn):
        last = fn.__name__ in ("end_turn", "force_end_turn")
        return mcp.tool(structured_output=False)(game.in_order(fn, last))

    # --- Turn ---------------------------------------------------------------

    @tool
    async def get_briefing() -> str:
        """The current turn at a glance: events, empire, cities, units, research, and what blocks the end of the turn."""
        return await game.briefing()

    @tool
    async def end_turn(turn: int, code: str, ctx: Context) -> str:
        """End your turn. Waits while the other civilizations move, then returns your next turn's briefing.

        `turn` is the number of the turn you are ending, and `code` is at the end of its briefing. If something must be settled first, the error lists it.
        """
        return await game.end_turn(ctx, turn, code, force=False)

    @tool
    async def force_end_turn(turn: int, code: str, ctx: Context) -> str:
        """End your turn even though some units have no orders. Other blockers still have to be settled."""
        return await game.end_turn(ctx, turn, code, force=True)

    @tool
    async def wait_for_turn(ctx: Context) -> str:
        """Wait until it is your turn, then return the briefing."""
        return await game.wait_for_turn(ctx)

    @tool
    async def get_turn_blockers() -> str:
        """What must be settled before the turn can end."""
        return views.blockers(await game.ask("get_turn_blockers", player_id=game.player_id))

    @tool
    async def get_events(limit: int = 30) -> str:
        """Past notifications and diplomatic messages, oldest first, including ones you have already seen."""
        history = list(game.player.history)[-max(1, limit):]
        game.take_events()
        return views.events(history) or "Nothing has happened yet."

    # --- Empire -------------------------------------------------------------

    @tool
    async def get_empire() -> str:
        """Gold, science, culture, faith, happiness, golden age and trade routes."""
        return views.empire(await game.ask("get_player_status", player_id=game.player_id))

    @tool
    async def get_demographics() -> str:
        """How you rank against the other civilizations, as on the Demographics screen."""
        reply = await game.ask("get_demographics")
        return views.demographics(reply, game.player_id)

    @tool
    async def get_research() -> str:
        """Current research and the technologies you can research now."""
        return views.research(await game.ask("get_available_techs", player_id=game.player_id))

    @tool
    async def choose_research(tech_id: int) -> str:
        """Set the technology to research."""
        return await game.act("choose_tech", tech_id=tech_id)

    @tool
    async def get_policies() -> str:
        """Social policies and branches: adopted, and open to adopt now."""
        return views.policies(await game.ask("get_available_policies", player_id=game.player_id))

    @tool
    async def adopt_policy(policy_id: Optional[int] = None, branch_id: Optional[int] = None) -> str:
        """Adopt a policy, or open a policy branch. Give one of the two IDs."""
        if (policy_id is None) == (branch_id is None):
            raise ToolError("Give either policy_id or branch_id.")
        return await game.act("adopt_policy", policy_id=policy_id, branch_id=branch_id)

    # --- Cities -------------------------------------------------------------

    @tool
    async def get_cities() -> str:
        """Your cities: growth, production, yields and strength."""
        return views.cities(await game.ask("get_cities", player_id=game.player_id))

    @tool
    async def get_city_production(city_id: int) -> str:
        """What a city can produce now, with the number of turns for each item."""
        return views.production(await game.ask("get_city_production", city_id=city_id))

    @tool
    async def set_city_production(city_id: int, order_type: OrderType, item_id: int) -> str:
        """Set what a city produces. Take order_type and item_id from get_city_production."""
        return await game.act(
            "set_city_production", city_id=city_id, order_type=ORDER_TYPES[order_type], item_id=item_id
        )

    @tool
    async def decide_captured_city(
        city_id: int,
        action: Literal["puppet", "annex", "raze", "destroy", "liberate"],
        liberate_to: Optional[int] = None,
    ) -> str:
        """Decide the fate of a city you captured. `liberate` needs liberate_to, the player who gets it back."""
        return await game.act("city_capture_decision", city_id=city_id, action=action, liberate_to=liberate_to)

    # --- Units --------------------------------------------------------------

    @tool
    async def get_units() -> str:
        """Your units: position, moves, health, and what each one is doing."""
        return views.units(await game.ask("get_units", player_id=game.player_id))

    @tool
    async def move_unit(unit_id: int, x: int, y: int) -> str:
        """Send a unit to a tile. A far destination takes several turns, and the unit keeps going by itself."""
        units = await game.ask("get_units", player_id=game.player_id)
        # The DLL's move_unit looks the ID up across all players and does not check the owner.
        if all(u["id"] != unit_id for u in units["units"]):
            raise ToolError(f"You have no unit {unit_id}.")
        return await game.act("move_unit", unit_id=unit_id, to=[x, y])

    @tool
    async def order_unit(unit_id: int, order: UnitOrder) -> str:
        """Give a unit an order.

        skip: do nothing this turn. sleep: stay until woken. fortify: hold and gain defence.
        alert: hold until an enemy comes near. heal: rest until healthy. pillage: wreck the improvement here.
        auto_explore: explore without further orders. found_city: settle here. delete: disband the unit.
        """
        return await game.act(f"unit_{order}", unit_id=unit_id)

    @tool
    async def ranged_attack(unit_id: int, x: int, y: int) -> str:
        """Fire a ranged unit at a tile."""
        return await game.act("unit_ranged_attack", unit_id=unit_id, target=[x, y])

    @tool
    async def get_reachable_tiles(unit_id: int) -> str:
        """Tiles a unit can reach or attack this turn."""
        return views.reachable(await game.ask("get_reachable_tiles", unit_id=unit_id))

    @tool
    async def get_build_options(unit_id: int, radius: int = 5) -> str:
        """Improvements a worker can build on the tiles around it."""
        return views.build_options(await game.ask("get_unit_build_options", unit_id=unit_id, radius=radius))

    @tool
    async def build_improvement(unit_id: int, build_type: int) -> str:
        """Start building on the tile where the worker stands. Take build_type from get_build_options."""
        return await game.act("unit_build", unit_id=unit_id, build_type=build_type)

    @tool
    async def get_promotions(unit_id: Optional[int] = None) -> str:
        """Promotions a unit has and can choose. Without unit_id: every unit that can be promoted now."""
        return views.promotions(await game.ask("get_unit_promotions", unit_id=unit_id))

    @tool
    async def promote_unit(unit_id: int, promotion_id: int) -> str:
        """Give a unit one of the promotions it can choose."""
        return await game.act("promote_unit", unit_id=unit_id, promotion_id=promotion_id)

    # --- Map ----------------------------------------------------------------

    @tool
    async def get_map(x: int, y: int, radius: int = 4) -> str:
        """The revealed tiles around a position: terrain, resources, improvements, owner, your units and cities."""
        tiles = await game.ask("get_visible_tiles")
        units = await game.ask("get_units", player_id=game.player_id)
        cities = await game.ask("get_cities", player_id=game.player_id)
        return views.map_region(tiles, units, cities, x, y, max(0, min(radius, 12)))

    # --- Diplomacy, religion, events ------------------------------------------

    @tool
    async def declare_war(player_id: int) -> str:
        """Declare war on a civilization or city-state."""
        return await game.act("declare_war", player_id=player_id)

    @tool
    async def answer_trade_offer(ai_player_id: int, accept: bool) -> str:
        """Accept or refuse the deal that another civilization has put on the table."""
        return await game.act("trade_respond", ai_player_id=ai_player_id, accept=accept)

    @tool
    async def choose_goody_hut_reward(goody_id: int) -> str:
        """Pick the reward from a goody hut, when a unit may choose it."""
        return await game.act("choose_goody_hut_reward", goody_id=goody_id)

    @tool
    async def get_decisions() -> str:
        """Special decisions that wait for you, with their options: a free technology or great person,
        a pantheon or religion, an ideology, World Congress proposals and votes, archaeology."""
        return views.decisions(await game.ask("get_decisions"))

    @tool
    async def choose_decision(kind: str, option: str, votes: Optional[int] = None) -> str:
        """Settle a decision from get_decisions with one of its options. votes: only for World Congress
        votes, how many to cast. You can split them over several calls."""
        return await game.act("choose_decision", kind=kind, option=option, votes=votes)

    @tool
    async def found_religion(
        religion_id: int,
        founder_belief_id: int,
        follower_belief_id: int,
        pantheon_belief_id: Optional[int] = None,
        bonus_belief_id: Optional[int] = None,
        religion_name: Optional[str] = None,
    ) -> str:
        """Found a religion. get_decisions lists the beliefs. pantheon_belief_id is needed only without a pantheon; bonus_belief_id only for Byzantium."""
        return await game.act(
            "found_religion", religion_id=religion_id, founder_belief_id=founder_belief_id,
            follower_belief_id=follower_belief_id, pantheon_belief_id=pantheon_belief_id,
            bonus_belief_id=bonus_belief_id, religion_name=religion_name,
        )

    @tool
    async def enhance_religion(follower2_belief_id: int, enhancer_belief_id: int) -> str:
        """Add a second follower belief and an enhancer belief to your religion. get_decisions lists them."""
        return await game.act(
            "enhance_religion", follower2_belief_id=follower2_belief_id, enhancer_belief_id=enhancer_belief_id
        )

    return mcp
