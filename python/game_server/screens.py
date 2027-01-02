"""Views of the game's other screens: map neighbours, unit panel, city, diplomacy, resources, victory, technologies.

Each takes a reply of a command in the DLL's PipeViews.cpp. Like views.py, they state facts and never suggest a move (D9).
"""

from __future__ import annotations

from typing import Iterable, Optional

from .views import Message, _hundredths, clean, hex_distance, targets as target_list, unit, wrap_width

YIELDS = ("food", "production", "gold", "science", "culture", "faith")


def yields(y: Message) -> str:
    return ", ".join(f"{y[n]} {n}" for n in YIELDS if y.get(n)) or "no yields"


def _xy(item: Message) -> str:
    return f"({item['x']},{item['y']})"


def _tags(item: Message, **names: str) -> list[str]:
    return [text for key, text in names.items() if item.get(key)]


# --- Foreign units and cities ---------------------------------------------------


def _owned(item: Message) -> str:
    return f"{clean(item['owner_name'])} (player {item['player_id']})" + (", at war with you" if item["at_war"] else "")


def foreign_unit(u: Message) -> str:
    text = f"{clean(u['name'])} of {_owned(u)}"
    if u["is_combat_unit"]:
        text += f", strength {u['strength']}"
        if u["ranged_strength"]:
            text += f", ranged {u['ranged_strength']}"
    if u["hit_points"] < u["max_hit_points"]:
        text += f", health {u['hit_points']}/{u['max_hit_points']}"
    return text + (", embarked" if u["is_embarked"] else "")


def foreign_city(c: Message) -> str:
    kind = "city-state" if c["is_city_state"] else "capital" if c["is_capital"] else "city"
    text = f"{kind} {clean(c['name'])} of {_owned(c)}"
    if not c["is_visible"]:
        return text + ", in fog"
    text += f", population {c['population']}, strength {_hundredths(c['strength'])}"
    return text + f", health {c['hit_points']}/{c['max_hit_points']}"


def foreign(r: Message, mine: Iterable[tuple[int, int]]) -> str:
    """Foreign units and cities in view, nearest to the player's own units and cities first."""
    mine = list(mine)

    def lines(items: list[Message], describe) -> list[str]:
        rows = []
        for item in items:
            distance = min((hex_distance(item["x"], item["y"], x, y, wrap_width(r)) for x, y in mine), default=None)
            near = "" if distance is None else f", distance {distance}"
            rows.append((distance or 0, item["y"], item["x"], f"- {_xy(item)}: {describe(item)}{near}"))
        return [row[3] for row in sorted(rows)]

    units = lines(r["units"], foreign_unit)
    cities = lines(r["cities"], foreign_city)
    note = " (distance is from your nearest unit or city)" if mine and (units or cities) else ""
    return "\n".join([f"Units{note}:", *(units or ["none in sight"]), "Cities:", *(cities or ["none known"])])


def foreign_by_tile(r: Message) -> dict[tuple[int, int], list[str]]:
    here: dict[tuple[int, int], list[str]] = {}
    for items, describe in ((r["cities"], foreign_city), (r["units"], foreign_unit)):
        for item in items:
            here.setdefault((item["x"], item["y"]), []).append(describe(item))
    return here


def target_names(r: Message) -> dict[tuple[int, int], str]:
    """What an attack on a tile would hit, in short."""
    return {(i["x"], i["y"]): clean(i["name"]) for items in (r["units"], r["cities"]) for i in items if i["at_war"]}


def own_unit(u: Message, r: Message) -> str:
    """A line for one of the player's units, with the enemies close to it: counting hexes by hand goes wrong."""
    names, rings = target_names(r), {1: [], 2: []}
    for (x, y), name in sorted(names.items()):
        distance = hex_distance(u["x"], u["y"], x, y, wrap_width(r))
        if distance in rings:
            rings[distance].append(f"({x},{y}) {name}")
    near = [f"{label}: {', '.join(rings[d])}" for d, label in ((1, "Next to it"), (2, "Two tiles away")) if rings[d]]
    return unit(u, target_list(u.get("attack_targets", []), names), ". ".join(near))


def own_units(units: Message, r: Message) -> str:
    return "\n".join(own_unit(u, r) for u in units["units"]) or "You have no units."


def enemy_near(r: Message, x: int, y: int, radius: int) -> bool:
    return any(hex_distance(u["x"], u["y"], x, y, wrap_width(r)) <= radius for u in r["units"] if u["at_war"])


def unused(status: Message, details: list[Message]) -> list[str]:
    """What the player could use now and the game does not ask about. `details` are the city screens."""
    lines = []
    for c in details:
        for currency in ("gold", "faith"):
            costs = [p["cost"] for p in c.get("purchases", []) if p["yield"] == currency and p["can_buy_now"]]
            if costs:
                what = "unit or building" if len(costs) == 1 else "units and buildings"
                lines.append(f"- {clean(c['name'])} can buy {len(costs)} {what} with {currency} now, from {min(costs)} {currency} (get_city)")
        tiles = [t["cost"] for t in c.get("tiles_for_sale", []) if t["cost"] * 100 <= status["gold"]["current_times100"]]
        if tiles:
            lines.append(f"- {clean(c['name'])} can buy {len(tiles)} tile{'s' * (len(tiles) > 1)} now, from {min(tiles)} gold (get_city)")
    trade = status.get("trade_routes", {})
    free = trade.get("international_available", 0) - trade.get("international_used", 0)
    if free > 0:
        lines.append(f"- {free} trade route{'s' * (free > 1)} not in use")
    return lines


def positions(units: Message, cities: Message) -> list[tuple[int, int]]:
    return [(i["x"], i["y"]) for i in (*units["units"], *cities["cities"])]


# --- Unit panel ------------------------------------------------------------------


def _route_yields(y: Message) -> str:
    sides: dict[str, list[str]] = {}
    for key, value in y.items():
        side, name = key.removesuffix("_times100").split("_", 1)
        sides.setdefault(side, []).append(f"{_hundredths(value, True)} {name}")
    return "; ".join(f"{side}: {', '.join(parts)}" for side, parts in sides.items())


_PLAIN_ORDERS = {"MISSION_SKIP", "MISSION_SLEEP", "COMMAND_DELETE"}  # order_unit has these


def unit_actions(r: Message) -> str:
    lines = [f"{r['unit_name']} (unit {r['unit_id']}) can do this now:"]
    actions = [a for a in r["actions"] if a["action"] not in _PLAIN_ORDERS]
    for a in actions:
        text = f"- {a['action']}: {clean(a['name'])}"
        for extra in (a.get("help"), a.get("note")):
            if extra:
                text = f"{text.rstrip('.')}. {clean(extra)}"
        lines.append(text)
        targets = a.get("targets", [])
        if any("name" in t for t in targets):
            for t in targets:
                line = f"  - {_xy(t)}" + (f" {clean(t['name'])}" if "name" in t else "")
                if "connection" in t:
                    line += f", connection {t['connection']}"
                if t.get("yields"):
                    line += f", per turn {_route_yields(t['yields'])}"
                lines.append(line)
        elif targets:
            lines.append("  Targets: " + " ".join(_xy(t) for t in targets))
        elif a.get("needs_target"):
            lines.append("  Needs x and y of a tile.")
    if not actions:
        lines = [f"{r['unit_name']} (unit {r['unit_id']}) has no special actions now."]
    if "upgrade_blocked" in r:
        lines.append(f"Upgrade to {clean(r['upgrade_to'])} for {r['upgrade_cost']} gold is not possible now: {clean(r['upgrade_blocked'])}")
    return "\n".join(lines)


def settle_sites(r: Message) -> str:
    if not r["sites"]:
        return "There is no explored tile where you can found a city."
    lines = [
        f"{r['total']} explored tiles allow a city. These score highest in the game's own estimate for its computer "
        "players, which weighs yields, resources and position. It does not know your plans. The best one counts as 100."
    ]
    best = max(s["value"] for s in r["sites"]) or 1
    for s in r["sites"]:
        tags = _tags(s, is_coastal="coast", is_river="river", is_fresh_water="fresh water")
        lines.append(f"- {_xy(s)}: {round(100 * s['value'] / best)}" + (f" ({', '.join(tags)})" if tags else ""))
    return "\n".join(lines)


# --- City screen -----------------------------------------------------------------


def city_detail(c: Message) -> str:
    lines = [
        f"{clean(c['name'])} (city {c['city_id']}) at {_xy(c)}, population {c['population']}, "
        f"health {c['hit_points']}/{c['max_hit_points']}"
    ]
    state = _tags(c, is_puppet="puppet", is_razing="being razed", is_blockaded="blockaded")
    if c["resistance_turns"] > 0:
        state.append(f"in resistance for {c['resistance_turns']} turns")
    if state:
        lines.append("State: " + ", ".join(state))

    border = c["border_growth"]
    line = f"Border growth: {_hundredths(border['culture_stored_times100'])}/{border['culture_needed']} culture"
    missing = border["culture_needed"] * 100 - border["culture_stored_times100"]
    rate = border["culture_per_turn_times100"]
    lines.append(line + (f", next tile in {max(1, -(-missing // rate))} turns" if rate > 0 else ", not growing"))

    lines.append(f"Citizens focus on: {c.get('focus', 'a mix').replace('_', ' ')}")
    buildings = []
    for b in c["buildings"]:
        text = clean(b["name"])
        if b.get("specialist_slots"):
            text += f" ({b['specialists']}/{b['specialist_slots']} {clean(b['specialist'])})"
        buildings.append(text)
    lines.append("Buildings (specialists working/places): " + (", ".join(buildings) or "none"))

    lines.append("Worked tiles:")
    lines += [f"- {_xy(t)}: {yields(t['yields'])}" for t in c["worked_tiles"]] or ["none"]
    if c["attack_targets"]:
        lines.append("The city can attack: " + " ".join(_xy(t) for t in c["attack_targets"]))

    for currency in ("gold", "faith"):
        offers = []
        for p in c["purchases"]:
            if p["yield"] == currency:
                key = "unit_type" if "unit_type" in p else "building_type"
                offers.append(f"{clean(p['name'])} ({key} {p[key]}) {p['cost']}" + ("" if p["can_buy_now"] else " (not now)"))
        if offers:
            lines.append(f"For sale for {currency}: " + ", ".join(offers))
    if c["tiles_for_sale"]:
        lines.append("Tiles for sale:")
        lines += [f"- {_xy(t)}: {t['cost']} gold, {yields(t['yields'])}" for t in c["tiles_for_sale"]]
    return "\n".join(lines)


# --- Diplomacy ---------------------------------------------------------------------


def _quest(q: Message) -> str:
    text = clean(q["name"])
    if "target" in q:
        text += f": {clean(q['target'])}"
    if "x" in q:
        text += f" at {_xy(q)}"
    if "leader_score" in q:
        text += f", you {q['your_score']}, leader {q['leader_score']}"
    return text + (f", {q['turns_left']} turns left" if "turns_left" in q else "")


def scores(r: Message) -> str:
    """The list of scores that a player always has in view."""
    parts = [f"you {r['your_score']}"]
    parts += [f"{clean(c['civilization'])} {c['score']}" + (" (at war with you)" if c["at_war"] else "")
              for c in r["civilizations"]]
    unmet = r["unmet_civilizations"]
    return f"Scores: {', '.join(parts)}" + (f". Not met yet: {unmet}" if unmet else "")


def diplomacy(r: Message) -> str:
    lines = [f"Your score: {r['your_score']}", "", "## Civilizations"]
    for c in r["civilizations"]:
        text = f"- {clean(c['civilization'])} (player {c['player_id']}), led by {clean(c['leader'])}: score {c['score']}, {clean(c['era'])}"
        if c["at_war"]:
            text += ", AT WAR with you"
        elif "attitude" in c:
            text += f", seems {c['attitude']}"
        for tag in _tags(
            c, declared_friendship="declared friendship", you_denounced_them="you denounced them",
            they_denounced_you="they denounced you", their_borders_open_to_you="their borders are open to you",
            your_borders_open_to_them="your borders are open to them", defensive_pact="defensive pact",
            research_agreement="research agreement",
        ):
            text += f", {tag}"
        lines.append(text + ("" if c["at_war"] or c["can_declare_war"] else ", you cannot declare war now"))
        if topics := c.get("topics"):
            lines.append("  talk_to_leader topics: " + ", ".join(
                t + (f" (about player {' or '.join(map(str, c[f'{t}_about']))})" if f"{t}_about" in c else "") for t in topics
            ))
    if not r["civilizations"]:
        lines.append("You have met no other civilization.")
    if r["unmet_civilizations"]:
        lines.append(f"Not met yet: {r['unmet_civilizations']}")

    lines += ["", "## City-states"]
    for s in r["city_states"]:
        kind = ", ".join(s[k] for k in ("trait", "personality") if k in s)
        text = f"- {clean(s['name'])} (player {s['player_id']}){f', {kind}' if kind else ''}: influence {s['influence']}"
        for tag in _tags(s, at_war="AT WAR with you", is_ally="your ally", you_protect_it="you protect it"):
            text += f", {tag}"
        if s["is_friend"] and not s["is_ally"]:
            text += ", friend"
        if "ally" in s:
            text += f", ally of {clean(s['ally'])}" + (f" (influence {s['ally_influence']})" if "ally_influence" in s else "")
        lines.append(text)
        lines += [f"  Quest: {_quest(q)}" for q in s["quests"]]
        if s["actions"]:
            lines.append("  Actions: " + "; ".join(
                a["action"] + (f" ({clean(a['note']).rstrip('.')})" if "note" in a else "") for a in s["actions"]
            ))
    if not r["city_states"]:
        lines.append("You have met no city-state.")
    return "\n".join(lines)


# --- Resources, victory, technologies ------------------------------------------------


def resources(r: Message) -> str:
    lines = []
    for usage in ("luxury", "strategic"):
        rows = [i for i in r["resources"] if i["usage"] == usage]
        lines.append(f"{usage.capitalize()} resources:" + ("" if rows else " none"))
        for i in rows:
            text = f"- {clean(i['name'])}: {i['available']} available of {i['total']}"
            for key, label in (("used", "used"), ("imported", "imported"), ("from_city_states", "from city-states"), ("exported", "exported")):
                if i[key]:
                    text += f", {i[key]} {label}"
            lines.append(text)
    return "\n".join(lines)


def _victory(v: Message) -> list[str]:
    lines = [f"## {clean(v['name'])}"]
    if v.get("victory") == "VICTORY_TIME":
        lines.append("When the turns run out, the highest score wins.")
    if "original_capitals" in v:
        lines.append("Original capitals that you know of:")
        lines += [
            f"- {clean(c['city'])}, founded by {clean(c['original_owner'])}, held by {clean(c['held_by'])}"
            for c in v["original_capitals"]
        ] or ["none"]
    elif "influence" in v:
        lines.append(
            f"Tourism: {_hundredths(v['tourism_per_turn_times100'], True)} per turn. You are influential over "
            f"{v['influential_civilizations']} of the {v['influential_needed']} civilizations you need."
        )
        lines += [
            f"- {clean(c['civilization'])}: {c.get('level', 'unknown')}, {c['percent']}% of their lifetime culture, "
            f"{_hundredths(c['per_turn_times100'], True)} per turn" for c in v["influence"]
        ]
    elif "votes_needed" in v:
        if not v["congress_exists"]:
            lines.append("The World Congress does not exist yet.")
        else:
            lines.append("The United Nations is active." if v["united_nations"] else "The World Congress is not the United Nations yet.")
            lines.append(f"You have {v['your_votes']} votes.")
        lines.append(f"Votes needed to win: {v['votes_needed']}")
    elif "projects" in v:
        for p in v["projects"]:
            others = "".join(f", {clean(o['civilization'])} {o['done']}" for o in p["others"])
            needs = f" (needs {clean(p['technology'])})" if p["technology"] else ""
            lines.append(f"- {clean(p['name'])}{needs}: you {p['done']}/{p['needed']}{others}")
    return lines


def victory(r: Message, turn: Optional[int]) -> str:
    limit = f" of {r['max_turns']}" if r["max_turns"] else ""
    parts = [f"Turn {turn}{limit}. Your score: {r['your_score']}."]
    parts += ["\n".join(_victory(v)) for v in r["victories"]]
    return "\n\n".join(parts)


def tech_tree(r: Message, era: Optional[str] = None, known: bool = False) -> str:
    """Technologies by era, in the order of the game. Known ones are left out unless asked for."""
    eras = list(dict.fromkeys(clean(t["era"]) for t in r["techs"]))
    lines, last = [], None
    for t in sorted(r["techs"], key=lambda t: eras.index(clean(t["era"]))):
        name = clean(t["era"])
        if (era and era.lower() not in name.lower()) or (t["known"] and not known):
            continue
        if name != last:
            lines.append(f"## {name}")
            last = name
        state = "known" if t["known"] else "can be researched now" if t["can_research"] else ""
        text = f"- {clean(t['name'])} (tech {t['tech_id']}), {t['cost']} science" + (f", {state}" if state else "")
        if t["requires"]:
            text += f". Needs {', '.join(clean(n) for n in t['requires'])}"
        if t["unlocks"]:
            text += f". Unlocks {', '.join(dict.fromkeys(clean(n) for n in t['unlocks']))}"
        lines.append(text)
    return "\n".join(lines) or f"No technology matches. Eras: {', '.join(eras)}"
