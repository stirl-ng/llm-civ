# Protocol v2: DLL ↔ Game Server

The link between the Civ V DLL (`GameStatePipe.cpp`) and the Game Server (`python/game_server/bridge.py`). It replaces the named pipe of v1 (`docs/protocol.md`). The reasons are in `docs/target-architecture.md` (D3 to D5).

## Transport

- TCP on `127.0.0.1`. The Game Server listens. The DLL is the client.
- The port is 8770. Set `CIV_LLM_PORT` in the environment of Civ V to use another one, for example to run two games on one machine.
- One JSON object per line, UTF-8, ended by `\n`.
- The DLL tries to connect about once a second, for as long as a game is loaded. Either side can restart.
- A new connection replaces the old one.

## Handshake

The first line of each connection comes from the DLL:

```json
{"type":"hello","protocol":2,"game_id":696192423,"player_id":0,"turn":12,"turn_active":true}
```

`turn_active` is true when the player can act now. The server takes the turn state from here after a reconnect, because events sent while the link was down are lost.

The server answers with `{"type":"hello_ack","protocol":2}`. If the versions differ, it sends `{"type":"error","code":"PROTOCOL_MISMATCH","protocol":2}`, closes the link, and logs which side to rebuild. The DLL sends nothing before `hello`.

## Requests

The server sends a command with a `request_id`. The DLL answers with a message that has the same `request_id`. A refusal has `"type":"error"` with a `code` and a `message`, or `"success":false` with an `error` object. The commands are the ones in `CvGame::HandlePipeCommand()`. The reply shapes are in `python/dlltest/schemas/`.

## Events

The DLL pushes these without a request. They have no `request_id`.

| Type | Meaning |
|---|---|
| `turn_start` | A human player's turn started |
| `turn_complete` | The turn is over for this player |
| `turn_end_cancelled` | The game took an accepted end of turn back |
| `game_start` | Once per load: the civilization, leader, trait and uniques (`unique_details` says what they do and replace), `difficulty`, `speed` and `map_size` |
| `game_over` | The game has a winner or the human player is out: `winner_team`, `victory_type`, and for each civilization its score, cities, and whether it is alive |
| `notification`, `popup_choice_needed`, `diplomatic_message`, `tech_researched` | Things that a player sees |
| `diplomatic_expired` | A leader's question or offer got no answer: `what` it was, and the `effect` |
| `heartbeat` | Every 5 seconds. Liveness only: the server never takes state from it (D15) |

## Decisions

The game asks a person for some choices in a popup, and the turn cannot end without them. `get_decisions` lists the open ones for the active player, and `choose_decision` settles one:

```json
{"type":"decisions_result","request_id":"7","player_id":0,"decisions":[{"kind":"league_vote","votes":3,"options":[{"option":"enact:4:1","name":"Yes","group":"Ban Luxury: Wine"}]}]}
{"type":"choose_decision","request_id":"8","kind":"league_vote","option":"enact:4:1","votes":3}
```

Only a listed option is accepted. The kinds are `free_tech`, `steal_tech:<player>`, `free_great_person`, `maya_great_person`, `faith_great_person`, `archaeology`, `ideology`, `pantheon`, `reformation_belief`, `league_proposal` and `league_vote`. `found_religion` and `enhance_religion` need several beliefs, so their entries list the beliefs and name the command to use in `tool`.

`select_pantheon` is the same as `choose_decision` with the kind `pantheon`. `found_religion` and `enhance_religion` work only while the decision is open, and only with beliefs from its list. The holy city is the city where the Great Prophet was used.

## Views and orders

These commands are in `PipeViews.cpp`. They are always for the active player, and they show only what that player can see. The reply type is the command with `_result`. An order answers `"success":true`, or `"success":false` with an `error`.

| Read | Returns | Orders that belong to it |
|---|---|---|
| `get_foreign_presence` | Foreign units in sight, and foreign cities that the player has discovered. Only a city in sight has its population, strength and hit points | |
| `get_unit_actions` `unit_id` | The buttons of the unit panel that work now: each has an `action` id, and a list of `targets` if it takes a tile | `unit_action` `unit_id`, `action`, `x`, `y`, `connection` |
| `get_settle_sites` `limit` | Explored tiles where a city can be founded, with the game's own estimate (`getPlotFoundValue`), highest first | |
| `get_city` `city_id` | Buildings, specialists, worked tiles, border growth, attack targets, what the city can buy, and tiles for sale | `city_purchase` `city_id`, `yield` (`gold` or `faith`), `unit_type` or `building_type`; `city_buy_tile`; `city_focus` `city_id`, `action`; `city_ranged_attack` |
| `get_diplomacy` | Civilizations and city-states that the player has met, with relations, influence, quests and the `actions` possible now. Each AI leader has the `topics` that can be brought up, and `<topic>_about` for those about a third player | `city_state_action` `player_id`, `action`; `talk_to_leader` `player_id`, `topic`, `about_player_id` |
| `get_resources` | Luxury and strategic resources | |
| `get_victory_progress` | One entry for each victory that the game allows | |
| `get_tech_tree` | All technologies: cost, requirements, and what each unlocks for this civilization | `choose_tech` |

`get_foreign_presence` and `get_visible_tiles` also send `map_width` and `map_wraps_x`, which are needed to measure distances. `x`, `y`, `to` and `target` of any command must be on the map: another position gets the error `INVALID_ARGUMENT`.

Some older reads also carry what a tooltip says:

- `get_available_policies`: `help` for each policy and branch that can be adopted. Branches that are already open are only in `unlocked_branches`.
- `get_city_production`: `cost`, `progress` and `help` of each item; `moves`, `strength`, `ranged_strength` and `range` of units; `maintenance`, `happiness`, `yields`, `yield_percent`, `specialist_slots` and `is_world_wonder` of buildings. A zero can be left out.
- `get_units`: for the active player's units `strength`, `ranged_strength`, `range`, `automated` (`build`, `explore` or `other`, when the unit acts by itself) and `attack_targets`, the tiles that a ranged unit can fire at now.
- `get_unit_build_options`: `turns` that this worker needs, and `yield_change` of the tile.

`move_unit` ends the automation of a unit.

Values that end in `_times100` are hundredths, as in the other replies. A city's `strength` is in hundredths too.

## AI leaders

In a game that the launcher started (`CIV_LLM_PORT` is set) no leader screen opens, because nobody could close it. What a leader says is a `diplomatic_message`. The code is in `PipeDiplomacy.cpp`.

**Questions and remarks.** If the leader screen would show buttons, the message has a `question_id` and the buttons as `answers`, with the game's own texts and tooltips:

```json
{"type":"diplomatic_message","player":1,"player_name":"Ethiopia","message":"...","question_id":13,"answers":[{"answer":1,"text":"I'll dig wherever I want."},{"answer":2,"text":"We meant no offense..."}],"no_answer":"you promise nothing and refuse nothing"}
{"type":"answer_leader","request_id":"9","question_id":13,"answer":2}
```

An answer does what the click does (`CvDiplomacyAI::DoFromUIDiploEvent`). The leader's reaction is another `diplomatic_message`, sent before the reply. The answers for each state are the ones in `DiscussionDialog.lua`.

**Offers.** A message with a `deal` is an offer, a gift, a request for help or a demand. `trade_respond` `ai_player_id`, `accept` answers it.

**No answer.** A question or an offer stands until the end of the turn after the one it was made in. It never blocks the end of a turn. Then a `diplomatic_expired` says what the silence did:

| | No answer |
|---|---|
| Question | Nothing. A person cannot leave these screens without an answer, so there is no button to imitate |
| Remark after a quarrel or a declaration of war | Same as answer 1, which only closes the screen. No event |
| Demand, request, gift | A refusal, as when a person closes the screen. A refused demand can mean war |
| Other offers | No deal |

Questions and offers are not in the save: after a reload they are gone.

**Talks.** `talk_to_leader` sends what a button of the discussion screen sends. `get_diplomacy` lists a topic only while its button would be there. `peace` is different: a person would fill in a trade screen, and here the leader makes the terms, which arrive as an offer. Not covered: a deal of the player's own making, demands and requests to a leader, and vassalage.

`test_leader_statement` makes a leader say something on demand, for `dlltest`. It works only if the game was started with `CIV_LLM_TEST` set.

## Changes from v1

- `session_id` is gone. A connection is one session, and `hello` starts it.
- There is no message size limit. v1 lost replies over 64 KB, such as a map of a few hundred tiles.
