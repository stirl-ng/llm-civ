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
from mcp.server.mcpserver import Context, Image
from mcp.server.mcpserver.exceptions import ToolError

from . import map_image, screens, views
from .bridge import Bridge, BridgeError, Message
from .game_log import LOG_DIR, GameLog
from .memory import Memory
from .state import GameState, PlayerState

# How often a waiting end_turn reports progress, so clients that reset their
# tool timeout on progress keep waiting.
PROGRESS_SECONDS = 15.0
# Agents send several calls in one message, and some harnesses send those over
# separate connections. The end of the turn lets the others arrive first.
END_TURN_DELAY = 0.1

# For any MCP client. The launcher gives its players fuller instructions (play/harness.py), so this stays short.
INSTRUCTIONS = "These tools play one civilization in a live game of Civilization V. get_briefing shows the current turn."

CITY_SIGHT = 3  # no city fires farther than this
ABOUT_SECONDS = 5.0  # game_start follows right after hello

UnitOrder = Literal[
    "skip", "sleep", "fortify", "alert", "heal", "pillage", "auto_explore", "found_city", "delete"
]
OrderType = Literal["unit", "building", "project", "process"]
Focus = Literal["default", "food", "production", "gold", "science", "culture", "great_people", "faith"]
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
        self.memory = Memory()
        self._max_turns: dict[Optional[int], int] = {}  # by game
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
        if reply.get("success") is False or isinstance(reply.get("error"), dict):  # some refusals carry only the error
            error = reply.get("error") or {}
            raise ToolError(f"{error.get('code')}: {error.get('message')}")
        return reply

    async def order(self, type_: str, **args: Any) -> Message:
        """Run a command that changes the game."""
        self.require_turn()
        return await self.ask(type_, **args)

    async def act(self, type_: str, **args: Any) -> str:
        """Run a command that changes the game, and report what came of it."""
        reply = await self.order(type_, **args)
        hidden = {"type", "request_id", "session_id", "game_id", "success", "player_id", "state_delta"}
        result = {k: v for k, v in reply.items() if k not in hidden}
        return self.with_events(f"Done. {json.dumps(result)}" if result else "Done.")

    async def units(self) -> dict[int, Message]:
        return {u["id"]: u for u in (await self.ask("get_units", player_id=self.player_id))["units"]}

    async def my_unit(self, unit_id: int) -> Message:
        # The DLL looks some IDs up across all players and does not check the owner.
        if not (unit := (await self.units()).get(unit_id)):
            raise ToolError(f"You have no unit {unit_id}.")
        return unit

    async def unit_report(self, unit_id: int, said: str = "Done.") -> str:
        """How the unit stands after an order, so that the agent need not ask."""
        unit = (await self.units()).get(unit_id)
        return self.with_events(f"{said} {await self.unit_line(unit) if unit else f'Unit {unit_id} is gone.'}")

    async def unit_line(self, unit: Message) -> str:
        return screens.own_unit(unit, await self.ask("get_foreign_presence"))

    async def things_at(self, x: int, y: int) -> dict[str, Message]:
        return views.things_at(await self.ask("get_foreign_presence"), x, y)

    async def attack(self, type_: str, at: tuple[int, int], **args: Any) -> str:
        """Attack a tile and say what the attack did, or what is there when it is refused."""
        self.require_turn()
        x, y = at
        before = await self.things_at(x, y)
        try:
            await self.order(type_, **args)
        except ToolError as e:
            there = f"{', '.join(before)} is there" if before else "nobody in sight there"
            raise ToolError(f"{str(e).rstrip('.')}. At ({x},{y}): {there}.") from e
        return f"Done. {views.fight(before, await self.things_at(x, y))}".strip()

    async def tile(self, x: int, y: int) -> str:
        reply = await self.ask("get_visible_tiles")
        found = [t for t in reply["tiles"] if (t["x"], t["y"]) == (x, y)]
        there = await self.things_at(x, y)
        return ", ".join([views.tile(found[0]) if found else "unexplored", *there])

    async def unlocks(self) -> dict[str, str]:
        return views.unlocks(await self.ask("get_tech_tree"))

    async def max_turns(self) -> Optional[int]:
        """The length of the game. It never changes, so one read is enough."""
        game = self.state.game_id
        if game not in self._max_turns:
            self._max_turns[game] = (await self.ask("get_victory_progress")).get("max_turns", 0)
        return self._max_turns[game] or None

    async def about(self) -> str:
        """Which game this is: the player's civilization and the settings. Empty if the game does not say."""
        late = time.monotonic() + ABOUT_SECONDS
        while self.state.game_start is None and (left := late - time.monotonic()) > 0:
            await self.state.wait_change(left)
        if self.state.game_start is None:
            return ""
        try:
            return views.about(self.state.game_start, await self.max_turns())
        except ToolError:
            return views.about(self.state.game_start, None)

    def require_turn(self) -> None:
        if over := self.over():
            raise ToolError(over)
        if self.player.active_turn is None:
            raise ToolError("It is not your turn. Call wait_for_turn.")
        self.memory.start_turn(self.state.game_id, self.player.active_turn)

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
        self.memory.start_turn(self.state.game_id, turn)
        status = await self.ask("get_player_status", player_id=pid)
        cities = await self.ask("get_cities", player_id=pid)
        units = await self.ask("get_units", player_id=pid)
        techs = await self.ask("get_available_techs", player_id=pid)
        blockers = await self.ask("get_turn_blockers", player_id=pid)
        others = await self.ask("get_foreign_presence")
        scores = screens.scores(await self.ask("get_diplomacy"))
        max_turns = await self.max_turns()
        foreign = screens.foreign(others, screens.positions(units, cities))
        names = screens.target_names(others)

        city_lines, details = [], []
        for c in cities["cities"]:
            try:
                detail = await self.ask("get_city", city_id=c["id"])
            except ToolError:  # the briefing is worth more than one city's details
                detail = {}
            details.append(detail)
            fire = ""
            if screens.enemy_near(others, c["x"], c["y"], CITY_SIGHT):
                fire = views.targets(detail.get("attack_targets", []), names)
            city_lines.append(views.city(c, self.memory.production.get(c["id"]), fire, detail.get("focus", "")))

        idle, waiting, busy = views.needing_orders(blockers), [], []
        for u in units["units"]:
            line = screens.own_unit(u, others)
            if u["id"] in idle:
                waiting.append(line + await self._why_idle(u))
            else:
                busy.append(line)

        research = views.current_research(techs)
        if not techs.get("current_research"):
            done = self.memory.research
            if done and all(t["name"] != done for t in techs["available_techs"]):
                research = f"{done} is researched.\n"
            else:
                research = ""
            research += views.research(techs, await self.unlocks())
        self.memory.look(cities, techs)
        # Take the events last: if a read fails, they stay for the next call.
        text = views.briefing(
            turn, max_turns, scores, self.take_events(), status, city_lines, waiting, busy, foreign, research, blockers,
            screens.unused(status, details),
        )
        return f'{text}\n\nTo end this turn: turn={turn}, code="{self.turn_code(turn)}"'

    async def _why_idle(self, u: Message) -> str:
        """What became of the last order of a unit that asks for a new one."""
        order = self.memory.units.get(u["id"])
        if order is None:
            return ""
        if order.explore:
            return ". It no longer explores by itself"
        here = (u["x"], u["y"]) == (order.x, order.y)
        if order.build_type is None:
            return ". It has arrived" if here else f". It stopped on its way to ({order.x},{order.y})"
        if not here:
            return ""
        options = await self.ask("get_unit_build_options", unit_id=u["id"], radius=0)
        left = any(b["build_type"] == order.build_type for t in options["tiles"] for b in t["available_builds"])
        return f". It stopped before this was done: {order.name}" if left else f". Finished: {order.name}"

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
                    raise ToolError(f"The game took the end of your turn back: {views.taken_back(cancelled)}")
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
        @functools.wraps(fn)
        async def timed(*args, **kwargs):
            start, ok = time.monotonic(), False
            try:
                result = await fn(*args, **kwargs)
                ok = True
                return result
            finally:
                # For game_server.timing. It is written at the end of the call.
                game.log.write("tool", {
                    "type": "tool_call", "tool": fn.__name__, "ok": ok, "seconds": round(time.monotonic() - start, 3),
                })
        # Around the timing, so that waiting in line does not count as server time.
        last = fn.__name__ in ("end_turn", "force_end_turn")
        return mcp.tool(structured_output=False)(game.in_order(timed, last))

    # --- Turn ---------------------------------------------------------------

    @tool
    async def get_briefing() -> str:
        """The current turn at a glance: events, empire, cities, units, research, and what holds up the end of the turn.
        end_turn already returns the next one, so this is for a second look."""
        return await game.briefing()

    @tool
    async def end_turn(turn: int, code: str, ctx: Context) -> str:
        """End your turn. Waits while the other civilizations move, then returns your next turn's briefing.

        `turn` is the number of the turn you are ending, and `code` is at the end of its briefing. If something must be
        settled first, the turn goes on and the error lists it. Sent together with orders, it ends the turn before you
        have read how they went.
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
        """Gold, science, culture, faith, happiness, golden age, trade routes, and what is special about your civilization."""
        about = f"\n\n{views.about(start, await game.max_turns())}" if (start := game.state.game_start) else ""
        return views.empire(await game.ask("get_player_status", player_id=game.player_id)) + about

    @tool
    async def get_demographics() -> str:
        """How you rank against the other civilizations, as on the Demographics screen."""
        reply = await game.ask("get_demographics")
        return views.demographics(reply, game.player_id)

    @tool
    async def get_research() -> str:
        """Current research and the technologies you can research now, with what each unlocks."""
        return views.research(await game.ask("get_available_techs", player_id=game.player_id), await game.unlocks())

    @tool
    async def choose_research(tech_id: int) -> str:
        """Set the technology to research."""
        reply = await game.order("choose_tech", tech_id=tech_id)
        game.memory.research = reply.get("tech_name")
        return game.with_events(f"Now researching {reply.get('tech_name', f'tech {tech_id}')}.")

    @tool
    async def get_policies() -> str:
        """Social policies and branches: adopted, and open to adopt now, with what they do."""
        return views.policies(await game.ask("get_available_policies", player_id=game.player_id))

    @tool
    async def adopt_policy(policy_id: Optional[int] = None, branch_id: Optional[int] = None) -> str:
        """Adopt a policy, or open a policy branch. Give one of the two IDs."""
        if (policy_id is None) == (branch_id is None):
            raise ToolError("Give either policy_id or branch_id.")
        reply = await game.order("adopt_policy", policy_id=policy_id, branch_id=branch_id)
        return game.with_events(f"{'Adopted' if branch_id is None else 'Opened'} {reply.get('name', 'it')}.")

    @tool
    async def get_tech_tree(era: Optional[str] = None, include_known: bool = False) -> str:
        """Technologies with their cost, what they need, and what they unlock for you. era: only this era, such as "Medieval"."""
        return screens.tech_tree(await game.ask("get_tech_tree"), era, include_known)

    @tool
    async def get_resources() -> str:
        """Your luxury and strategic resources: how many you have, use, import and export."""
        return screens.resources(await game.ask("get_resources"))

    @tool
    async def get_victory_progress() -> str:
        """Where you stand for each kind of victory that is possible in this game, and the turn limit."""
        return screens.victory(await game.ask("get_victory_progress"), game.player.active_turn)

    # --- Cities -------------------------------------------------------------

    @tool
    async def get_city(city_id: int) -> str:
        """The city screen: buildings, specialists, worked tiles, border growth, and what it can buy or attack now."""
        return screens.city_detail(await game.ask("get_city", city_id=city_id))

    @tool
    async def buy_in_city(
        city_id: int, currency: Literal["gold", "faith"],
        unit_type: Optional[int] = None, building_type: Optional[int] = None,
    ) -> str:
        """Buy a unit or a building at once. get_city lists the offers. Give one of unit_type and building_type."""
        if (unit_type is None) == (building_type is None):
            raise ToolError("Give either unit_type or building_type.")
        return await game.act(
            "city_purchase", **{"city_id": city_id, "yield": currency, "unit_type": unit_type, "building_type": building_type}
        )

    @tool
    async def buy_tile(city_id: int, x: int, y: int) -> str:
        """Buy a tile for a city with gold. get_city lists the tiles for sale."""
        return await game.act("city_buy_tile", city_id=city_id, x=x, y=y)

    @tool
    async def set_city_focus(city_id: int, focus: Focus) -> str:
        """Tell the citizens of a city what to work for, such as food to grow or production to build. They then pick
        their tiles themselves. You can change it on any turn."""
        return await game.act("city_focus", city_id=city_id, action=focus)

    @tool
    async def city_attack(city_id: int, x: int, y: int) -> str:
        """Fire from a city at a unit, once a turn. The briefing and get_city list the tiles it can fire at."""
        return game.with_events(await game.attack("city_ranged_attack", (x, y), city_id=city_id, x=x, y=y))

    @tool
    async def get_cities() -> str:
        """Your cities: growth, production, yields and strength."""
        return views.cities(await game.ask("get_cities", player_id=game.player_id))

    @tool
    async def get_city_production(city_id: int) -> str:
        """What a city can produce now: turns, cost and effects of each item."""
        return views.production(await game.ask("get_city_production", city_id=city_id))

    @tool
    async def set_city_production(city_id: int, order_type: OrderType, item_id: int) -> str:
        """Set what a city produces. Take order_type and item_id from get_city_production."""
        reply = await game.order(
            "set_city_production", city_id=city_id, order_type=ORDER_TYPES[order_type], item_id=item_id
        )
        if name := reply.get("item_name"):
            game.memory.production[city_id] = name
        return game.with_events(f"City {city_id} now produces {name or 'it'}.")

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
        return screens.own_units(
            await game.ask("get_units", player_id=game.player_id), await game.ask("get_foreign_presence")
        )

    @tool
    async def move_unit(unit_id: int, x: int, y: int) -> str:
        """Send a unit to a tile. A far destination takes several turns, and the unit keeps going by itself.

        Moving a melee unit onto a tile next to it with an enemy is how it attacks. Ranged units use ranged_attack.
        """
        game.require_turn()
        await game.my_unit(unit_id)
        before = await game.things_at(x, y)
        await game.order("move_unit", unit_id=unit_id, to=[x, y])
        game.memory.moved(unit_id, x, y)
        unit = (await game.units()).get(unit_id)
        walking = bool(unit) and unit.get("activity") == "MISSION"
        enemy = any(t["at_war"] for t in before.values()) and not walking
        hit = views.fight(before, await game.things_at(x, y)) if enemy else ""
        if unit and not hit and not walking and (unit["x"], unit["y"]) != (x, y):
            return game.with_events(f"It is not on its way to ({x},{y}), which is {await game.tile(x, y)}. {await game.unit_line(unit)}")
        return await game.unit_report(unit_id, f"Done. {hit}".strip())

    @tool
    async def order_unit(unit_id: int, order: UnitOrder) -> str:
        """Give a unit an order.

        skip: do nothing this turn, and ask again on the next. sleep: stay until you give another order.
        fortify: stay until you give another order, with a growing defence bonus. alert: stay until an enemy comes near.
        heal: rest until healthy, a part of it between turns. It needs a damaged unit that has not
        moved or fought this turn. Moving ends it. pillage: wreck the improvement here.
        auto_explore: explore on every turn until you give another order. Being hit or choosing a promotion ends it too.
        found_city: settle here, which uses up the
        settler. delete: disband the unit for good.
        """
        await game.order(f"unit_{order}", unit_id=unit_id)
        game.memory.units.pop(unit_id, None)
        if order == "auto_explore":
            game.memory.exploring(unit_id)
        said = {"found_city": "The city is founded.", "delete": "The unit is disbanded."}.get(order)
        return game.with_events(said) if said else await game.unit_report(unit_id)

    @tool
    async def ranged_attack(unit_id: int, x: int, y: int) -> str:
        """Fire a ranged unit at an enemy. It needs moves left, the range, and a clear view: hills, forest and jungle in
        between block it. The reply says what the shot did."""
        return game.with_events(await game.attack("unit_ranged_attack", (x, y), unit_id=unit_id, target=[x, y]))

    @tool
    async def get_unit_actions(unit_id: int) -> str:
        """Every special thing a unit can do now, with its targets: upgrade, trade routes, great people's actions,
        spreading or founding a religion, airlift, automation. Plain moves and improvements have their own tools."""
        return screens.unit_actions(await game.ask("get_unit_actions", unit_id=unit_id))

    @tool
    async def do_unit_action(
        unit_id: int, action: str, x: Optional[int] = None, y: Optional[int] = None, connection: Optional[int] = None
    ) -> str:
        """Do one of the actions from get_unit_actions. Give x and y, and connection for a trade route, if it has targets.
        Many of these use the unit up."""
        game.memory.units.pop(unit_id, None)
        await game.order("unit_action", unit_id=unit_id, action=action, x=x, y=y, connection=connection)
        return await game.unit_report(unit_id)

    @tool
    async def get_settle_sites(limit: int = 15) -> str:
        """Explored tiles where you can found a city, with the value that the game's own estimate gives them."""
        return screens.settle_sites(await game.ask("get_settle_sites", limit=max(1, limit)))

    @tool
    async def get_reachable_tiles(unit_id: int) -> str:
        """Tiles a unit can walk to or attack by walking this turn. It does not show what a ranged unit can fire at."""
        return views.reachable(await game.ask("get_reachable_tiles", unit_id=unit_id))

    @tool
    async def get_build_options(unit_id: int, radius: int = 5) -> str:
        """What a worker can build on the tiles around it, with the turns it takes and what it changes about the tile."""
        return views.build_options(await game.ask("get_unit_build_options", unit_id=unit_id, radius=radius))

    @tool
    async def build_improvement(unit_id: int, build_type: int) -> str:
        """Start building on the tile where the worker stands. Take build_type from get_build_options.

        It takes several turns and goes on by itself. A worker stops when enemies come close, unless a combat unit of
        yours stands on its tile. Work that is done stays done, so the same order later goes on from there.
        """
        unit = await game.my_unit(unit_id)
        try:
            reply = await game.order("unit_build", unit_id=unit_id, build_type=build_type)
        except ToolError as e:
            options = await game.ask("get_unit_build_options", unit_id=unit_id, radius=0)
            x, y = unit["x"], unit["y"]
            here = {**options, "tiles": [t for t in options["tiles"] if (t["x"], t["y"]) == (x, y)]}
            raise ToolError(
                f"{str(e).rstrip('.')}. The unit stands on ({x},{y}), which is {await game.tile(x, y)}, with "
                f"{views.moves(unit['moves_remaining'])} moves left. It can build here: {views.builds_here(here)}"
            ) from e
        where, name = reply.get("state_delta", {}), (reply.get("result") or {}).get("build_name", "its work")
        game.memory.building(unit_id, where.get("x"), where.get("y"), build_type, name)
        return await game.unit_report(unit_id)

    @tool
    async def get_promotions(unit_id: Optional[int] = None) -> str:
        """Promotions a unit has and can choose. Without unit_id: every unit that can be promoted now."""
        return views.promotions(await game.ask("get_unit_promotions", unit_id=unit_id))

    @tool
    async def promote_unit(unit_id: int, promotion_id: int) -> str:
        """Give a unit one of the promotions it can choose. This costs no moves and works at once, so the unit can still
        act on the same turn."""
        reply = await game.order("promote_unit", unit_id=unit_id, promotion_id=promotion_id)
        return await game.unit_report(unit_id, f"Promoted: {reply.get('promoted', {}).get('name', promotion_id)}.")

    # --- Map ----------------------------------------------------------------

    @tool
    async def get_map(x: int, y: int, radius: int = 4) -> str:
        """The revealed tiles around a position, nearest first: terrain, resources, yields, improvements, owner, and all
        units and cities in view. Each has its distance, so radius=1 lists the six tiles next to the position."""
        tiles = await game.ask("get_visible_tiles")
        units = await game.ask("get_units", player_id=game.player_id)
        cities = await game.ask("get_cities", player_id=game.player_id)
        others = screens.foreign_by_tile(await game.ask("get_foreign_presence"))
        return views.map_region(tiles, units, cities, others, x, y, max(0, min(radius, 12)))

    @tool
    async def get_map_image(
        x: int, y: int, radius: int = 3, fields: Optional[list[map_image.Field]] = None, color_by: map_image.Field = "terrain",
        find: str = "", fog: bool = True,
    ) -> list:
        """A picture of the revealed map around a position, north up, with a list of the units and cities in it and their IDs.

        Each tile has its coordinate x,y as the heading, then "key: value" lines. What it does not have is not written.
        fields: which lines to write. The default is owner, unit, city, improvement and terrain. From radius 5 on it is
          owner, unit and city, because more tiles leave less room for each. Your list replaces the default, so name
          everything you want, as in ["owner", "unit", "resource", "yields"]. The coordinate and "fog: yes" are always there.
          owner: "owner: Cahokia", "entry: trespass". entry is there for others' land: open, closed (your units cannot
            enter), trespass (they can, and it costs influence with that city-state) or at war.
          unit: "unit: Roman Archer"
          city: "city: St. Petersburg, size 2"
          improvement: "improvement: Mine", "route: road"
          terrain: "terrain: plains hills", "feature: forest", "river: yes"
          resource: "resource: 4 Horses"
          yields: "yields: 2F 1P". F food, P production, G gold, S science, C culture, Fa faith.
          unit_stats: "HP 78, moves 2/2, level 1" for your units, "HP 71, strength 9, ranged 9" for others'.
        color_by: the field that gives the tiles their colour. For terrain: green grass, yellow plains, pale sand desert,
          grey-green tundra, white snow, light blue coast, darker blue ocean, grey mountain. Borders, units and cities are blue for yours, red for those
          at war with you, and purple for others.
        find: writes out only the tiles that have this in any field, such as iron, Cahokia or archer.
        fog: true includes the tiles that are not in sight now, as you last saw them, in a greyer colour. false leaves them
          out. Black is unexplored, or left out.
        radius: up to 17."""
        view = map_image.View(x, y, radius, tuple(fields or ()), color_by, find, fog)
        scene = map_image.Scene(
            tiles=await game.ask("get_visible_tiles"), units=await game.ask("get_units", player_id=game.player_id),
            cities=await game.ask("get_cities", player_id=game.player_id), foreign=await game.ask("get_foreign_presence"),
            diplomacy=await game.ask("get_diplomacy"), player_id=game.player_id,
            empire=(game.state.game_start or {}).get("civilization", ""),
        )
        picture, left_out = map_image.draw(scene, view)
        text = map_image.caption(scene, view, left_out)
        return [text, Image(data=picture, format="png")]

    # --- Diplomacy, religion, events ------------------------------------------

    @tool
    async def get_diplomacy() -> str:
        """Civilizations and city-states you have met: score, relations, influence, quests, what you can
        bring up with each leader, and what you can do with each city-state."""
        return screens.diplomacy(await game.ask("get_diplomacy"))

    @tool
    async def city_state_action(player_id: int, action: str) -> str:
        """Deal with a city-state: one of the actions that get_diplomacy lists for it, such as gift_small or make_peace."""
        return await game.act("city_state_action", player_id=player_id, action=action)

    @tool
    async def declare_war(player_id: int) -> str:
        """Declare war on a civilization or city-state."""
        return await game.act("declare_war", player_id=player_id)

    @tool
    async def answer_trade_offer(ai_player_id: int, accept: bool) -> str:
        """Accept or refuse the deal that another civilization has put on the table."""
        return await game.act("trade_respond", ai_player_id=ai_player_id, accept=accept)

    @tool
    async def answer_leader(question_id: int, answer: int) -> str:
        """Answer a question or remark of another leader with one of the numbered answers that came with it."""
        return await game.act("answer_leader", question_id=question_id, answer=answer)

    @tool
    async def talk_to_leader(player_id: int, topic: str, about_player_id: Optional[int] = None) -> str:
        """Bring something up with the leader of another civilization. get_diplomacy lists the topics that are open now.
        peace: ask for their terms, which you can then accept or refuse.
        friendship: propose a declaration of friendship. end_friendship: end it, which angers them.
        denounce: condemn them in front of every leader.
        stop_settling, stop_spying, stop_converting, stop_digging: ask them not to do that to you any more.
        move_troops: ask them to take their army away from your border. If they refuse, they declare war on you.
        share_intrigue: warn them of a plot that your spies found.
        joint_war: ask a friend to attack a third civilization with you. It can start at once.
        ask_opinion: ask what they think of a third civilization.
        about_player_id: the third civilization, for joint_war and ask_opinion."""
        return await game.act("talk_to_leader", player_id=player_id, topic=topic, about_player_id=about_player_id)

    @tool
    async def choose_goody_hut_reward(goody_id: int) -> str:
        """Pick the reward from a goody hut, when a unit may choose it."""
        return await game.act("choose_goody_hut_reward", goody_id=goody_id)

    @tool
    async def get_decisions() -> str:
        """Special decisions that wait for you, with their options: a free technology or great person,
        a pantheon or religion, an ideology, World Congress proposals and votes, archaeology."""
        reply = await game.ask("get_decisions")
        techs = any(d["kind"] == "free_tech" for d in reply["decisions"])
        return views.decisions(reply, await game.unlocks() if techs else None)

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
