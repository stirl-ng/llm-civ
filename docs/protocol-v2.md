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
| `game_start` | Settings of the game, once per load |
| `game_over` | The game has a winner or the human player is out: `winner_team`, `victory_type`, and for each civilization its score, cities, and whether it is alive |
| `notification`, `popup_choice_needed`, `diplomatic_message`, `tech_researched` | Things that a player sees |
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
| `get_diplomacy` | Civilizations and city-states that the player has met, with relations, influence, quests and the `actions` possible now | `city_state_action` `player_id`, `action` |
| `get_resources` | Luxury and strategic resources | |
| `get_victory_progress` | One entry for each victory that the game allows | |
| `get_tech_tree` | All technologies: cost, requirements, and what each unlocks for this civilization | `choose_tech` |

`get_foreign_presence` and `get_visible_tiles` also send `map_width` and `map_wraps_x`, which are needed to measure distances. `x`, `y`, `to` and `target` of any command must be on the map: another position gets the error `INVALID_ARGUMENT`.

Values that end in `_times100` are hundredths, as in the other replies. A city's `strength` is in hundredths too.

## Changes from v1

- `session_id` is gone. A connection is one session, and `hello` starts it.
- There is no message size limit. v1 lost replies over 64 KB, such as a map of a few hundred tiles.
