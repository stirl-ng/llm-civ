# Testing the DLL

`python/dlltest/` is a pytest suite that drives the DLL directly over protocol v2 (`docs/protocol-v2.md`), with no LLM. Run it after every DLL change instead of letting an agent play. A full run takes about 30 seconds.

The harness listens on the Game Server's port, so stop the Game Server first; the harness refuses to start while another process has the port.

## The loop

1. Build and deploy: `.\scripts\build-and-deploy.ps1` (close Civ V first; the game locks the DLL).
2. Start Civ V and go to **Mods → Next → Load Game → `dlltest_base`** (mod version 149) or **`dlltest_base_v152`** (version 152).
  - Check out the DLL source that matches the installed build. `test_leaders.py` takes the statement numbers from it, and they differ between versions.
   - The save must be loaded through **Mods**. Modded games save to `ModdedSaves\`, not `Saves\`; a save from `Saves\` loads without the mod and turns it off.
   - The "Continue your journey" screen closes by itself after about 2 seconds when the mod is running. If it waits for a click, the base-game DLL is loaded.
3. Run the suite from `python/`:

```bash
.venv/Scripts/python.exe -m pytest dlltest -v
```

4. Before the next run, reload the save. The write and turn tests change the game; the harness skips the snapshot and write tests, or stops, when it finds the game moved on.

First time on a machine: `.\scripts\install-test-saves.ps1` copies the test saves into `ModdedSaves\single\dlltest_*`.

## What runs

| Module | Marker | Needs the game | Checks |
|---|---|---|---|
| `test_coverage.py` | | no | Every `msgType` in `HandlePipeCommand()` has a test |
| `test_snapshots.py` | `snapshot` | fresh save | Read replies match `snapshots/<save>/*.json` |
| `test_commands.py` | `smoke` | yes | Each read answers with its type and keys; bad input gets an error with its `request_id`, and the DLL still answers a ping |
| `test_writes.py` | `smoke` | fresh save | Each write command, then a read-back of the game; commands the save cannot carry out are refused |
| `test_coordinates.py` | `smoke` | yes, any game with `--any-game` | The DLL and the Python code mean the same tile by (x, y), and a position off the map is rejected |
| `test_leaders.py` | `smoke` | yes, any game with `--any-game` | What AI leaders ask, each answer to it, offers, talks, and what no answer does. Skips without a met leader, and the test save has none |
| `test_turns.py` | `smoke`, `soak` | yes | Ending a turn pushes the next `turn_start` and heartbeats keep coming |

Every reply and pushed event is also checked against `schemas/<type>.json` (JSON Schema). The schemas are the first draft of the protocol v2 message spec.

Useful options:

| Option | Effect |
|---|---|
| `-m smoke` / `-m snapshot` | Run only that group |
| `--soak-turns 20` | Also end 20 turns and report the turn where the DLL hangs or crashes |
| `--update-schemas` | Merge every message seen into its schema instead of checking it. Review the diff before committing |
| `--update-snapshots` | Rewrite the snapshots from this run. Commit them with the DLL change that caused them |
| `--any-game` | Accept a game that is not a test save. For `test_leaders.py`, and for `test_coordinates.py`: `pytest dlltest/test_coordinates.py --any-game -v`, once on a small map and once on a large one |
| `--connect-timeout 60` | Wait longer for the DLL to connect |

The run order is fixed in `conftest.py`: coverage, snapshots, reads, writes, coordinates, leaders, turns.

`test_leaders.py` needs a game where you have met leaders and, for four of the questions, a city-state. Any game around turn 40 will do. It makes leaders speak with `test_leader_statement`, which the DLL accepts only if Civ V was started with the environment variable `CIV_LLM_TEST` set. It declares wars and breaks promises, so do not save that game.

A schema only knows the reply shapes it has seen. If a run fails only because a reply took a shape the schema has not seen yet (a success where drafting saw a refusal), merge the logged replies instead of reloading and drafting again, then review the diff:

```bash
.venv/Scripts/python.exe -m dlltest.schema logs/dlltest/game_<game_id>.jsonl
```

## When something fails

- Each run logs the full exchange (requests, replies, events) to `python/logs/dlltest/game_<game_id>.jsonl`.
- The DLL's own log is `Documents/My Games/Sid Meier's Civilization 5/Logs/LLMCiv/game_state_pipe.log`.
- "The loaded game is not a known test save": load a `dlltest_*` save, or add the new save to `python/dlltest/saves.yaml`.
- "No connection": check that the mod's DLL is the one loaded. The link starts only after the load screen closes (`CvGame::DoGameStarted()`).
- A test marked `xfail` names a Linear issue for a known DLL bug. When the bug is fixed the test passes, `strict=True` then fails the run, and the mark comes off.

## Adding to it

- **New pipe command:** `test_coverage.py` fails until a test sends it. Add a read test to `test_commands.py` or a write test with a read-back to `test_writes.py`, then run once with `--update-schemas` and review the new schema.
- **New test save:** make it in a modded game, copy it to `python/dlltest/saves/<name>.Civ5Save`, and add its `game_id` and turn to `saves.yaml`. The harness prints the `game_id` of whatever game is loaded.
- **Tests that need a rare situation** (pantheon available, city capture, goody hut choice) need their own save; gate them on `game.save`.
