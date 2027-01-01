"""Perception views: DLL replies as the text a player would read off the screen.

Views state facts. They never suggest a move (D9). docs/information-gaps.md is
the spec for what each view must show.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

Message = dict[str, Any]

# TerrainTypes and FeatureTypes in CvGameCoreDLLUtil/include/CvEnums.h
TERRAIN = {0: "Grassland", 1: "Plains", 2: "Desert", 3: "Tundra", 4: "Snow", 5: "Coast", 6: "Ocean", 7: "Mountain"}
FEATURE = {0: "Ice", 1: "Jungle", 2: "Marsh", 3: "Oasis", 4: "Flood Plains", 5: "Forest", 6: "Fallout"}
ROUTE = {0: "road", 1: "railroad"}

MOVE_DENOMINATOR = 60  # the engine counts 60 for each movement point

_BLOCKERS = {
    "POLICY": "a social policy can be adopted",
    "FREE_POLICY": "a free social policy can be adopted",
    "RESEARCH": "no research is chosen",
    "FREE_TECH": "a free technology can be chosen (get_decisions)",
    "PRODUCTION": "a city has nothing to produce",
    "UNITS": "needs orders",
    "UNIT_NEEDS_ORDERS": "needs orders",
    "STACKED_UNITS": "shares a tile with another unit and cannot stay there",
    "UNIT_PROMOTION": "has a promotion to choose",
    "FOUND_PANTHEON": "a pantheon can be founded (get_decisions)",
    "FOUND_RELIGION": "a religion can be founded (get_decisions)",
    "ENHANCE_RELIGION": "a religion can be enhanced (get_decisions)",
    "ADD_REFORMATION_BELIEF": "a reformation belief can be chosen (get_decisions)",
    "FREE_ITEMS": "a free great person can be chosen (get_decisions)",
    "MAYA_LONG_COUNT": "a great person of the Long Count can be chosen (get_decisions)",
    "FAITH_GREAT_PERSON": "a great person can be chosen with faith (get_decisions)",
    "STEAL_TECH": "a spy can steal a technology (get_decisions)",
    "CHOOSE_ARCHAEOLOGY": "a dig is finished (get_decisions)",
    "CHOOSE_IDEOLOGY": "an ideology can be chosen (get_decisions)",
    "LEAGUE_CALL_FOR_PROPOSALS": "the World Congress waits for a proposal (get_decisions)",
    "LEAGUE_CALL_FOR_VOTES": "the World Congress waits for votes (get_decisions)",
    "CHOOSE_CITY_FATE": "a captured city needs a decision",
}


def clean(text: str) -> str:
    """Remove Civ V markup: [ICON_FOOD], [COLOR_X]..[ENDCOLOR], [LINK=..]..[\\LINK]."""
    text = text.replace("[NEWLINE]", " ")
    text = re.sub(r"\[(?:ICON_|COLOR|ENDCOLOR|LINK|\\LINK|/LINK|TAB)[^\]]*\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _hundredths(value: Optional[int], sign: bool = False) -> str:
    number = (value or 0) / 100
    return f"{number:+g}" if sign else f"{number:g}"


def _moves(value: int) -> str:
    return f"{round(value / MOVE_DENOMINATOR, 1):g}"


def empire(s: Message) -> str:
    gold, culture, faith = s["gold"], s["culture"], s["faith"]
    age, happy = s["golden_age"], s["happiness"]
    if age["is_active"]:
        age_text = f"active, {age['turns_remaining']} turns left"
    else:
        age_text = f"{_hundredths(age['progress_times100'])}/{age['progress_threshold']} progress"
    trade = s.get("trade_routes", {})
    return "\n".join([
        f"Gold: {_hundredths(gold['current_times100'])} ({_hundredths(gold['per_turn_times100'], True)} per turn)",
        f"Science: {_hundredths(s['science']['per_turn_times100'], True)} per turn",
        f"Culture: {_hundredths(culture['current_times100'])}/{culture['next_policy_cost']} to next policy "
        f"({_hundredths(culture['per_turn_times100'], True)} per turn)",
        f"Faith: {_hundredths(faith['current_times100'])} ({_hundredths(faith['per_turn_times100'], True)} per turn)",
        f"Happiness: {happy['excess']:+d}" + (" (empire is unhappy)" if happy["is_empire_unhappy"] else ""),
        f"Golden age: {age_text}",
        f"Trade routes: {trade.get('international_used', 0)} used, {trade.get('international_available', 0)} available",
    ])


def city(c: Message) -> str:
    food, y = c.get("food") or {}, c.get("yields_per_turn") or {}
    prod = c.get("production")
    tags = [t for t, on in (("capital", c.get("is_capital")), ("puppet", c.get("is_puppet"))) if on]
    line = f"{c['name']} (city {c['id']}) at ({c['x']},{c['y']})" + (f" [{', '.join(tags)}]" if tags else "")
    line += f", population {c['population']}"
    if food:
        line += f", food {food['stored']}/{food['threshold']}"
        turns = food.get("turns_to_growth")
        surplus = y.get("food_times100", 0)
        if surplus > 0 and turns is not None and turns >= 0:
            line += f" (grows in {turns} turns)"
        else:
            line += " (not growing)"
    line += f", strength {_hundredths(c.get('strength'))}"
    line += (
        f"\n  Producing: {prod['name']}, {prod['turns_left']} turns left" if prod else "\n  Producing: nothing"
    )
    if y:
        names = ("food", "production", "gold", "science", "culture", "faith")
        line += "\n  Per turn: " + ", ".join(
            f"{_hundredths(y.get(f'{n}_times100'), True)} {n}" for n in names
        )
    return line


def cities(r: Message) -> str:
    return "\n".join(city(c) for c in r["cities"]) or "You have no cities."


def unit(u: Message) -> str:
    line = f"{u['unit_type_name']} (unit {u['id']}) at ({u['x']},{u['y']})"
    line += f", moves {_moves(u['moves_remaining'])}/{_moves(u['max_moves'])}"
    if u.get("damage"):
        line += f", health {u['max_hit_points'] - u['damage']}/{u['max_hit_points']}"
    if u.get("is_combat_unit"):
        line += f", level {u['level']}, {u['experience']} XP"
    activity = u.get("activity", "AWAKE")
    if activity == "MISSION":
        doing = u.get("mission", "mission").removeprefix("MISSION_").replace("_", " ").lower()
        if target := u.get("mission_target"):
            doing += f" ({target['x']},{target['y']})"
        elif build := u.get("build_name"):
            doing += f": {clean(build)}"
        line += f", on a mission: {doing}"
    elif activity != "AWAKE":
        line += f", {activity.lower()}"
    if u.get("promotion_ready"):
        line += ", promotion ready"
    if u.get("is_embarked"):
        line += ", embarked"
    if u.get("is_trespassing"):
        line += f", trespassing in player {u.get('territory_owner')}'s land"
    return line


def units(r: Message) -> str:
    return "\n".join(unit(u) for u in r["units"]) or "You have no units."


def research(r: Message) -> str:
    now = r.get("current_research")
    line = f"Researching: {now['name']}, {now['turns_left']} turns left" if now else "Researching: nothing"
    options = ", ".join(f"{t['name']} (tech {t['id']}, {t['turns']} turns)" for t in r["available_techs"])
    return f"{line}\nAvailable: {options or 'none'}"


def blocker(b: Message) -> str:
    kind = b["type"].removeprefix("ENDTURN_BLOCKING_")
    text = _BLOCKERS.get(kind, kind.replace("_", " ").lower())
    if "unit_id" in b:
        return f"{b['unit_name']} (unit {b['unit_id']}) at ({b['x']},{b['y']}) {text}"
    if kind == "GOODY_HUT_CHOICE":
        details = {k: v for k, v in b.items() if k not in ("type", "type_id")}
        return f"a goody hut reward must be chosen: {json.dumps(details)}"
    return text


def blockers(r: Message) -> str:
    return "\n".join(f"- {blocker(b)}" for b in r["blockers"]) or "Nothing. The turn can end."


def decisions(r: Message) -> str:
    parts = []
    for decision in r["decisions"]:
        how = f"use {decision['tool']}" if "tool" in decision else f'choose_decision(kind="{decision["kind"]}", option=...)'
        votes = f", {decision['votes']} votes to cast" if "votes" in decision else ""
        lines, group = [f"## {decision['kind'].replace('_', ' ')}{votes}: {how}"], None
        for option in decision["options"]:
            if option.get("group") != group:
                group = option.get("group")
                if group:
                    lines.append(f"{clean(group)}:")
            text = clean(option.get("help", ""))
            lines.append(f"- {option['option']}: {clean(option['name'])}" + (f". {text}" if text else ""))
        parts.append("\n".join(lines))
    return "\n\n".join(parts) or "No special decisions wait for you."


def offer(deal: Message, leader: Optional[int]) -> str:
    """The two sides of a deal that an AI leader offers, and how to answer."""
    items = deal.get("items", [])
    sides = []
    for who, theirs in (("They give", True), ("You give", False)):
        given = [i.get("text") or json.dumps(i) for i in items if (i.get("from_player") == leader) is theirs]
        sides.append(f"{who}: {clean(', '.join(given)) or 'nothing'}.")
    return f"Deal offered. {' '.join(sides)} answer_trade_offer(ai_player_id={leader}, accept=...) answers it."


def question(m: Message) -> str:
    """The answers that a leader's question can have, and how to give one."""
    lines = [f"answer_leader(question_id={m['question_id']}, answer=...) answers it:"]
    for a in m["answers"]:
        lines.append(f"  {a['answer']}. {clean(a['text'])}" + (f" ({clean(a['note'])})" if "note" in a else ""))
    return "\n".join(lines)


def no_answer(m: Message) -> str:
    """Until when an offer or a question stands, and what it means to leave it."""
    until = f"It stands until the end of turn {m['turn'] + 1}. " if "turn" in m else ""
    return f"{until}No answer: {m['no_answer']}."


def event(m: Message) -> str:
    kind, turn = m["type"], m.get("turn")
    prefix = f"[turn {turn}] " if turn is not None else ""
    if kind == "notification":
        summary, message = clean(m.get("summary", "")), clean(m.get("message", ""))
        text = message if summary in message else f"{summary}: {message}" if message else summary
        if m.get("x", -1) >= 0 and m.get("y", -1) >= 0:
            text += f" (at {m['x']},{m['y']})"
        return prefix + text
    if kind in ("diplomatic_message", "diplomatic_expired"):
        leader = f"{m['player_name']} (player {m.get('player')})" if m.get("player_name") else f"Player {m.get('player')}"
    if kind == "diplomatic_expired":
        return f"{prefix}The {m['what']} from {leader} has expired. {m['effect']}"
    if kind == "diplomatic_message":
        text = f"{leader} says: {clean(m.get('message', '')) or '(nothing)'}"
        if deal := m.get("deal"):
            text += f" {offer(deal, m.get('player'))}"
        if m.get("answers"):
            text += f" {question(m)}"
        if "no_answer" in m:
            text += f"{chr(10) + '  ' if m.get('answers') else ' '}{no_answer(m)}"
        return prefix + text
    if kind == "tech_researched":
        return f"{prefix}Research finished: tech {m.get('tech')}"
    hidden = {"type", "turn", "game_id", "session_id", "player_id", "request_id", "popup_type"}
    title = m.get("popup_type", kind).replace("_", " ")
    return f"{prefix}{title}: {json.dumps({k: v for k, v in m.items() if k not in hidden})}"


def events(items: Iterable[Message]) -> str:
    return "\n".join(f"- {event(m)}" for m in items)


def briefing(
    turn: int, new: list[Message], status: Message, city_reply: Message,
    unit_reply: Message, tech_reply: Message, blocker_reply: Message, foreign: str,
) -> str:
    date = f" ({status['turn_string']})" if status.get("turn_string") else ""
    return "\n\n".join([
        f"# Turn {turn}{date}",
        f"## Since you last looked\n{events(new) or 'Nothing new.'}",
        f"## Empire\n{empire(status)}",
        f"## Cities\n{cities(city_reply)}",
        f"## Units\n{units(unit_reply)}",
        f"## Foreign units in sight, and foreign cities\n{foreign}",
        f"## Research\n{research(tech_reply)}",
        f"## Must be settled before the turn can end\n{blockers(blocker_reply)}",
    ])


# --- Map -------------------------------------------------------------------


def hex_distance(x1: int, y1: int, x2: int, y2: int, width: int = 0) -> int:
    """Tiles between two plots. Odd rows are shifted half a tile right.

    Pass the map width when the map wraps around east to west (see wrap_width).
    """
    dr = y2 - y1
    dq = (x2 - y2 // 2) - (x1 - y1 // 2)
    return min(max(abs(q), abs(dr), abs(q + dr)) for q in ((dq - width, dq, dq + width) if width else (dq,)))


def wrap_width(reply: Message) -> int:
    """The width to pass to hex_distance: 0 on a map with edges. Most map types wrap."""
    return reply["map_width"] if reply.get("map_wraps_x", True) else 0


def tile(t: Message) -> str:
    if t["is_mountain"]:
        parts = ["Mountain"]
    else:
        parts = [TERRAIN.get(t["terrain_type"], f"terrain {t['terrain_type']}")]
        if t["is_hills"]:
            parts.append("hills")
    if t["feature_type"] >= 0:
        # Natural wonders are features too, and only the DLL knows their names.
        parts.append(FEATURE.get(t["feature_type"]) or clean(t.get("feature_name", f"feature {t['feature_type']}")))
    if t.get("is_river"):
        parts.append("river")
    if name := t.get("resource_name"):
        count = t.get("resource_quantity", 1)
        parts.append(f"{count} {clean(name)}" if count > 1 else clean(name))
    if name := t.get("improvement_name"):
        parts.append(clean(name) + (" (pillaged)" if t.get("improvement_pillaged") else ""))
    if "route_type" in t:
        parts.append(ROUTE.get(t["route_type"], "route") + (" (pillaged)" if t.get("route_pillaged") else ""))
    if "owner_id" in t:
        name = f"{clean(t['owner_name'])} (player {t['owner_id']})" if "owner_name" in t else f"player {t['owner_id']}"
        parts.append(f"owned by {name}")
    if "yields" in t:
        parts.append("+".join(f"{v} {k}" for k, v in t["yields"].items()) or "no yields")
    if not t["is_visible"]:
        parts.append("in fog, as last seen")
    return ", ".join(parts)


def map_region(
    tiles_reply: Message, units_reply: Message, cities_reply: Message, others: dict[tuple[int, int], list[str]],
    x: int, y: int, radius: int,
) -> str:
    """`others` is what foreign players have on each tile."""
    width = tiles_reply["map_width"]
    here: dict[tuple[int, int], list[str]] = {}
    for c in cities_reply["cities"]:
        here.setdefault((c["x"], c["y"]), []).append(f"your city {c['name']}")
    for u in units_reply["units"]:
        here.setdefault((u["x"], u["y"]), []).append(f"your {u['unit_type_name']} (unit {u['id']})")

    rows = []
    for t in tiles_reply["tiles"]:
        distance = hex_distance(x, y, t["x"], t["y"], wrap_width(tiles_reply))
        if distance <= radius:
            text = f"({t['x']},{t['y']}) distance {distance}: {tile(t)}"
            if found := here.get((t["x"], t["y"]), []) + others.get((t["x"], t["y"]), []):
                text += " | " + ", ".join(found)
            rows.append((distance, t["y"], t["x"], text))
    rows.sort()
    header = (
        f"Revealed tiles within {radius} of ({x},{y}). The map is {width} wide and {tiles_reply['map_height']} high, "
        f"and {'wraps around from east to west' if wrap_width(tiles_reply) else 'does not wrap around'}; "
        "y grows to the north. Tiles not listed are unexplored."
    )
    return header + "\n" + ("\n".join(r[3] for r in rows) or "No tile in this area is revealed.")


# --- Lists of choices ---------------------------------------------------------


def _named(items: list[Message], label: str) -> str:
    return ", ".join(f"{clean(i['name'])} ({label} {i['id']})" for i in items) or "none"


def policies(r: Message) -> str:
    return "\n".join([
        f"Culture: {r['culture']}/{r['next_policy_cost']}",
        f"Policies you can adopt: {_named(r['adoptable_policies'], 'policy')}",
        f"Branches you can open: {_named(r['unlockable_branches'], 'branch')}",
        f"Open branches: {_named(r['unlocked_branches'], 'branch')}",
        f"Adopted: {_named(r['adopted_policies'], 'policy')}",
    ])


def production(r: Message) -> str:
    now = r.get("current_production")
    lines = [
        f"{r['city_name']} (city {r['city_id']}) is producing "
        + (f"{clean(now['name'])}, {now['turns_remaining']} turns left" if now else "nothing")
    ]
    groups = (
        ("unit", "trainable_units"), ("building", "constructable_buildings"),
        ("project", "creatable_projects"), ("process", "maintainable_processes"),
    )
    for order_type, key in groups:
        items = ", ".join(
            f"{clean(i['name'])} (item {i['id']}" + (f", {i['turns']} turns)" if "turns" in i else ")")
            for i in r.get(key, [])
        )
        lines.append(f"order_type {order_type}: {items or 'none'}")
    return "\n".join(lines)


def reachable(r: Message) -> str:
    lines = [f"Unit {r['unit_id']} at ({r['unit_position']['x']},{r['unit_position']['y']}), "
             f"moves {_moves(r['moves_remaining'])}"]
    for t in r["tiles"]:
        if t["can_attack"]:
            lines.append(f"({t['x']},{t['y']}): can attack")
        elif t["can_enter"]:
            lines.append(f"({t['x']},{t['y']}): {_moves(t['moves_left'])} moves left on arrival")
    return "\n".join(lines)


def build_options(r: Message) -> str:
    lines = []
    for t in r["tiles"]:
        builds = ", ".join(
            f"{clean(b['build_name'])} (build_type {b['build_type']})" for b in t["available_builds"]
        )
        if builds:
            lines.append(f"({t['x']},{t['y']}): {builds}")
    return "\n".join(lines) or "Nothing to build in this area."


def promotions(r: Message) -> str:
    lines = []
    for u in r["units"]:
        lines.append(
            f"{u['unit_name']} (unit {u['unit_id']}) level {u['level']}, "
            f"{u['experience']}/{u['experience_needed']} XP" + (", promotion ready" if u["promotion_ready"] else "")
        )
        has = ", ".join(clean(p["name"]) for p in u["promotions"])
        lines.append(f"  Has: {has or 'none'}")
        for p in u["available_promotions"]:
            text = f"  Can choose: {clean(p['name'])} (promotion {p['promotion_id']})"
            lines.append(text + (f": {clean(p['help'])}" if p.get("help") else ""))
    return "\n".join(lines) or "No unit can be promoted now."


def demographics(r: Message, player_id: int) -> str:
    """Your value and rank, with the best, average and worst. Other civs' values stay unnamed, as in the game."""
    me = next((p["stats"] for p in r["players"] if p["player_id"] == player_id), None)
    if me is None:
        return "You are not in the demographics."
    lines = []
    for stat, ranking in r["rankings"].items():
        rank = 1 + sum(p["stats"][stat] > me[stat] for p in r["players"])
        lines.append(
            f"{stat}: {me[stat]}, rank {rank} of {len(r['players'])} "
            f"(best {ranking['best']}, average {ranking['average']}, worst {ranking['worst']})"
        )
    return "\n".join(lines)


def game_over(m: Message, player_id: int) -> str:
    """The end of the game: who won, how, and the final standings."""
    players = sorted(m.get("players", []), key=lambda p: -p["score"])
    me = next((p for p in players if p["player_id"] == player_id), None)
    winners = [p["civ"] for p in players if p["team"] == m.get("winner_team")]
    how = (m.get("victory_type") or "").removeprefix("VICTORY_").replace("_", " ").lower()
    if me and me["team"] == m.get("winner_team"):
        result = "You won"
    elif winners:
        result = f"{' and '.join(winners)} won"
    elif me and not me["alive"]:
        result = "Your civilization was eliminated"
    else:
        result = "Nobody won"
    lines = [f"# The game is over (turn {m['turn']})", result + (f" by {how} victory." if how and winners else ".")]
    lines.append("\nFinal scores:")
    for p in players:
        notes = " (you)" if p["player_id"] == player_id else ""
        notes += "" if p["alive"] else ", eliminated"
        lines.append(f"- {p['civ']}{notes}: {p['score']}, {p['cities']} cities")
    return "\n".join(lines)
