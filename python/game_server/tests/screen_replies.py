"""Replies of the DLL's PipeViews.cpp, written by hand from its source.

Replace them with recordings once the commands have run in a real game.
"""

from __future__ import annotations

from typing import Any


def _reply(command: str, **fields: Any) -> dict[str, Any]:
    return {"type": f"{command}_result", **fields}


FOREIGN = _reply(
    "get_foreign_presence", map_width=80, map_wraps_x=True,
    units=[
        dict(player_id=63, owner_name="Barbarians", at_war=True, name="Brute", x=51, y=18, hit_points=70,
             max_hit_points=100, strength=8, ranged_strength=0, is_combat_unit=True, is_embarked=False),
        dict(player_id=1, owner_name="Rome", at_war=False, name="Settler", x=40, y=17, hit_points=100,
             max_hit_points=100, strength=0, ranged_strength=0, is_combat_unit=False, is_embarked=True),
    ],
    cities=[
        dict(player_id=1, owner_name="Rome", at_war=False, name="Rome", x=40, y=20, is_capital=True,
             is_city_state=False, is_visible=False),
        dict(player_id=22, owner_name="Geneva", at_war=False, name="Geneva", x=54, y=17, is_capital=True,
             is_city_state=True, is_visible=True, population=3, strength=1250, hit_points=200, max_hit_points=200),
    ],
)

UNIT_ACTIONS = _reply(
    "get_unit_actions", unit_id=1060, unit_name="Caravan",
    actions=[
        dict(action="COMMAND_UPGRADE", name="Upgrade", help="Upgrade this unit.",
             note="Becomes Swordsman for 80 gold. You have 37."),
        dict(action="MISSION_RANGE_ATTACK", name="Ranged Attack", needs_target=True, targets=[dict(x=51, y=18)]),
        dict(action="MISSION_ROUTE_TO", name="Build Route To", needs_target=True),
        dict(action="MISSION_ESTABLISH_TRADE_ROUTE", name="Establish Trade Route", needs_target=True, targets=[
            dict(x=54, y=17, connection=0, name="Geneva (Geneva), international",
                 yields=dict(your_gold_times100=350, their_gold_times100=100)),
        ]),
    ],
)

SETTLE_SITES = _reply(
    "get_settle_sites", total=12,
    sites=[dict(x=45, y=15, value=5200, is_coastal=True, is_river=True, is_fresh_water=True),
           dict(x=47, y=22, value=3100, is_coastal=False, is_river=False, is_fresh_water=False)],
)

CITY = _reply(
    "get_city", city_id=1025, name="Paris", x=50, y=17, population=2, hit_points=200, max_hit_points=200,
    is_puppet=False, resistance_turns=0, is_razing=False, is_blockaded=False,
    border_growth=dict(culture_stored_times100=650, culture_needed=15, culture_per_turn_times100=200), focus="default",
    buildings=[dict(building_type=1, name="Palace"),
               dict(building_type=9, name="Market", specialist="Merchant", specialists=0, specialist_slots=1)],
    worked_tiles=[dict(x=50, y=17, yields=dict(food=2, production=2, gold=1)), dict(x=51, y=17, yields={})],
    attack_targets=[dict(x=51, y=18)],
    purchases=[dict(unit_type=75, name="Warrior", cost=200, can_buy_now=False, **{"yield": "gold"}),
               dict(building_type=12, name="Shrine", cost=120, can_buy_now=True, **{"yield": "faith"})],
    tiles_for_sale=[dict(x=52, y=17, cost=50, yields=dict(food=1, gold=2))],
)

DIPLOMACY = _reply(
    "get_diplomacy", your_score=61,
    civilizations=[
        dict(player_id=1, civilization="Rome", leader="Augustus Caesar", score=70, era="Ancient Era", at_war=False,
             can_declare_war=False, attitude="guarded", declared_friendship=False, you_denounced_them=False,
             they_denounced_you=True, their_borders_open_to_you=False, your_borders_open_to_them=False,
             defensive_pact=False, research_agreement=False, topics=["friendship", "joint_war"], joint_war_about=[3, 4]),
        dict(player_id=2, civilization="China", leader="Wu Zetian", score=55, era="Ancient Era", at_war=True,
             can_declare_war=False, declared_friendship=False, you_denounced_them=False, they_denounced_you=False,
             their_borders_open_to_you=False, your_borders_open_to_them=False, defensive_pact=False,
             research_agreement=False),
    ],
    unmet_civilizations=3,
    city_states=[
        dict(player_id=22, name="Geneva", personality="friendly", trait="religious", at_war=False, influence=15,
             is_friend=False, is_ally=False, ally="Rome", ally_influence=65, you_protect_it=False,
             quests=[dict(quest_type=1, name="destroy a barbarian camp", x=44, y=12, turns_left=20),
                     dict(quest_type=12, name="gain the most faith", your_score=3, leader_score=9),
                     dict(quest_type=3, name="build a wonder", target="Pyramids")],
             actions=[dict(action="gift_small", note="250 gold for 20 influence."), dict(action="pledge_protection")]),
        dict(player_id=23, name="Kabul", at_war=True, influence=-60, is_friend=False, is_ally=False,
             you_protect_it=False, quests=[], actions=[dict(action="make_peace", note="The war ends at once.")]),
    ],
)

RESOURCES = _reply("get_resources", resources=[
    dict(resource_type=1, name="[ICON_RES_IRON] Iron", usage="strategic", total=4, used=1, available=3, imported=0,
         from_city_states=2, exported=0),
])

VICTORY = _reply(
    "get_victory_progress", max_turns=500, your_score=61,
    victories=[
        dict(victory="VICTORY_TIME", name="Time"),
        dict(victory="VICTORY_SPACE_RACE", name="Science", projects=[
            dict(name="SS Booster", needed=3, done=1, technology="Robotics", others=[dict(civilization="Rome", done=2)])]),
        dict(victory="VICTORY_DOMINATION", name="Domination", original_capitals=[
            dict(city="Paris", original_owner="France", held_by="France")]),
        dict(victory="VICTORY_CULTURAL", name="Cultural", tourism_per_turn_times100=250, influential_civilizations=0,
             influential_needed=5, influence=[dict(civilization="Rome", level="exotic", percent=12, per_turn_times100=300)]),
        dict(victory="VICTORY_DIPLOMATIC", name="Diplomatic", congress_exists=True, united_nations=False,
             votes_needed=20, your_votes=2),
        dict(victory="VICTORY_DIPLOMATIC", name="Diplomatic", congress_exists=False, united_nations=False, votes_needed=20),
    ],
)

TECH_TREE = _reply("get_tech_tree", techs=[
    dict(tech_id=0, name="Agriculture", era="Ancient Era", cost=20, known=True, can_research=False, requires=[],
         unlocks=["Farm"]),
    dict(tech_id=8, name="Sailing", era="Ancient Era", cost=55, known=False, can_research=True,
         requires=["Agriculture"], unlocks=["Trireme", "reveals Fish"]),
    dict(tech_id=20, name="Theology", era="Medieval Era", cost=440, known=False, can_research=False,
         requires=["Drama and Poetry"], unlocks=[]),
])

READS = [FOREIGN, UNIT_ACTIONS, SETTLE_SITES, CITY, DIPLOMACY, RESOURCES, VICTORY, TECH_TREE]

_REFUSAL = dict(success=False, error=dict(code="CANNOT_DO_ACTION", message="Not now"))
WRITES = [
    _reply(command, **fields)
    for command in ("unit_action", "city_purchase", "city_buy_tile", "city_focus", "city_ranged_attack", "city_state_action")
    for fields in (dict(success=True, **(dict(influence=35) if command == "city_state_action" else {})), _REFUSAL)
]
