# What the player is told

How the instructions, the briefing and the replies to orders are written, and why. Read it before you change any of them. The rules come from `target-architecture.md` (D9) and `MODEL_WELFARE.md`.

## Where the text lives

| What | Where | When the model sees it |
|---|---|---|
| Instructions | `INSTRUCTIONS` in `python/play/harness.py` | Always. They outlast every summary |
| "Your game": civilization, leader, trait, uniques, settings | `views.about`, added to the instructions by the launcher, and in `get_empire` | Always |
| Tool descriptions | Docstrings in `python/game_server/server.py` | Always |
| Briefing | `GameServer.briefing` and `views.briefing` | Returned by `end_turn` |
| Replies to orders and refusals | `GameServer.unit_report`, `attack`, `_refusal` | After each order |
| First message, and the one after a stop | `START` and `RESUME` in `harness.py` | Once for each session |

## Rules

1. **State facts, never a move.** "A trade route is free" is a fact. "You should send a caravan" is not ours to say.
2. **Invite, do not command.** The player owns its aims. No "your task is", no required notes or reviews.
3. **Show what a person sees.** A choice comes with its effect, cost and time, as the tooltip has it. A name alone makes the model play from memory, and this mod differs from what it remembers.
4. **Say what became of an order.** A person sees a worker stop and an enemy lose health. The model knows only what the reply says. A reply shows the unit as it now stands, so no second read is needed.
5. **Say what waits silently.** The game insists on a few things only. The briefing lists what else is open in its own part, where it applies. A list in the instructions alone was forgotten within 15 turns.
6. **Say each thing once.** The briefing stays in the context for the rest of the game, so a repeated line costs on every later turn. Notifications that repeat another part are left out. Choices appear when there is something to choose.
7. **An error says what to do with it.** A refused attack says what stands on the tile. A refused end of turn lists what to settle.
8. **Plain words.** No engine units (60 for one move), no raw JSON, no icon codes.

## What the first long games showed

From two 100-turn games on 2027-01-01 (Sonnet, one game for each tool set). Each line led to a change.

| Seen | Change |
|---|---|
| The model was never told its civilization, trait, uniques or the length of the game | "Your game" in the instructions, turn limit and scores at the top of the briefing |
| Policies and production were lists of names | Effects, cost and upkeep next to each choice |
| A worker that enemies had stopped was listed only as "needs orders", several turns in a row | The briefing says which work was not finished, or that it is finished |
| An exploring scout ignored move orders | The unit line shows the automation, and a move ends it |
| About one in four shots was refused, and the reply to a hit said nothing | Units and cities show what they can fire at, and the reply gives the damage |
| 39 of 239 `end_turn` calls were refused, 37 of them sent together with orders. But 153 such calls worked, and each saved a round trip | The instructions say what sending it along means, and leave the choice to the player |
| 11 and 14 turns without any order, with gold and a trade route unused | "Nothing. The turn can end." is gone, and the briefing lists purchases and trade routes that are open |
| A later 15-turn game (Sonnet in Pi) never opened a city, 7 turns had no order, and a refused move did not say that the tile was water | The list of what is open moved from the instructions into the briefing, and a move that leads nowhere says what the tile is |
| A 60-turn game (Sonnet in Pi) worked out hex neighbours by hand in most fights, sometimes wrongly | Every line of an own unit names the enemies next to it and two tiles away |
| In the same game it was unsure whether healing or a promotion ends the turn, and got no reason for a refused upgrade | The tools say what healing and promotions cost, and `get_unit_actions` says why an upgrade is not possible |

## The map as a picture

`get_map_image` draws the map from the game's data (`game_server/map_image.py`), so nothing changes on the screen. `get_map` has the same tiles as text.

What duke decided after seeing the first versions (2027-01-02):

- **Words, no symbols.** Each tile is written as YAML-like "key: value" lines, such as `yields: 1F 1P`, centred under the coordinate, which is the heading. What a tile does not have is not written, and names are short, so that it does not get wordy.
- **Civilizations by name.** "Russian Archer", not "your Archer". The text that comes along says which civilization is yours. The DLL gives no adjective, so `map_image.py` has a table. City-states keep their name.
- **A simple default.** Owner, unit, city, improvement, terrain and the coordinate, which is about what a person sees at a glance. Resources, yields and unit details (`unit_stats`: HP, moves left and level for your units, HP and strength for others') come only when asked for, also in the text. The tool's description has an example of each field. There is no "all", because that is too much.
- **The model chooses.** `fields` says which lines to write, `color_by` which field gives the colour (terrain by default), and `find` writes out only the tiles that have a word such as iron.
- **Whose land it is matters**, because models trespass by accident. In the 60-turn game two units stood in the land of a city-state, on four turns in all. So others' land has a line on what entering means: open, closed, trespass or at war.
- **Fog in words.** A tile that is not in sight says `fog: yes`. `fog=false` leaves such tiles out.

| Picture, from turn 35 of that game | Claude | GPT |
|---|---|---|
| Radius 3, the default | 1,548 tokens | 1,460 |
| The same with owner, unit, unit details, resource and yields | 1,628 | 1,505 |
| Radius 4, the default | 2,244 | 2,052 |
| All that was known, with owner, units and cities (the default from radius 5 on) | 2,809 | 2,595 |
| The same, `find=iron` | 2,450 | 2,219 |

- Token counts follow from the size: 28-pixel patches for Claude, 32-pixel patches times 1.2 for GPT-6 (the figure for `gpt-6-astra`, not checked for other models).
- Tiles are as small as their text allows, and the price stays near 3,000 tokens at most, except for very large areas. Where that leaves no room, the coordinates get the size of the other lines, and then a tile loses its least important lines and shows "...", and the text that comes along names the fields that are missing.
- Claude Code and Pi pass the picture on unchanged up to 2000 pixels, and shrink a wider one to JPEG. So no picture is wider.
- In Codex, GPT calls tools from a script, and gets a picture only if the script says `image(...)`. Codex tells it so. With `text(...)` it gets the data as letters, which is useless and long.
- Units and cities with their IDs, and the owners of the land, come along as text, because reading a position off a picture can go wrong.
- Whether the picture makes the play better is not known yet. `--without get_map_image` gives the other side of a comparison.

## Checking a change

- `python -m pytest game_server play` covers the text. `play/tests/test_harnesses.py` checks that each installed harness really sends the instructions.
- Whether a change makes the play better only shows in games: same save, same player, several games for each side, then `python -m scorecard`. One game for each side proves nothing.
