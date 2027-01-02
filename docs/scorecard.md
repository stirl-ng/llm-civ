# Scorecard

`python -m scorecard` reads the run folders that `python -m play` leaves in `~/llm-civ-runs` and answers three questions: how did each game end, how well did the LLM play, and which model or tool set does better (D14 in `target-architecture.md`).

```bash
cd python
python -m scorecard                                    # every run
python -m scorecard ~/llm-civ-runs --html report.html  # also a page with charts
python -m scorecard path/to/run path/to/game_123.jsonl # chosen runs or bare game logs
```

## The rating

The rating says how strong the civilization is next to its rivals in the same game, from 0 to 100.

- For each stat: mine / (mine + the average rival's) × 100.
- The rating is the weighted average: population 25, production 20, science per turn 15, known techs 10, land 10, gold 10, military 10.
- 50 is level with the average rival, 67 is twice as strong, 33 is half as strong. An eliminated civilization rates 0. A conquered rival counts as 0 in the average.

The numbers come from the Demographics screen, which the driver logs for every civilization at the start of each turn. The agent does not see that read. The weights are a judgement, not a measurement. They are in one place, `WEIGHTS` in `python/scorecard/rating.py`, and old runs can be rated again after a change.

**The outcome is separate.** Winning does not raise the rating, because a strong civilization can lose to a science victory and a weak one can win a vote. Read both.

**It is relative.** When the rival also does better, a better game can get the same rating. Read it next to science, citizens and cities, which are absolute.

**Why not Civ's own score?** It counts wonders and land heavily and says nothing about rivals. It is used only for the final place.

## Comparing

- A row is one model in one harness with one tool set. Rows are compared only within the same setup: the same save, or the same map size, speed, difficulty and number of players.
- Runs that differ in effort, context limit, prompt or provider get their own rows, and the row names what differs. Runs from before these were recorded count as default effort and context with the harness's own prompt. A new harness version does not split a row, but the table of runs shows it.
- When runs with the same tool set label had different game tools, the row also names the commit, so they are not averaged together. Only Claude Code lists its tools in the log.
- All ratings in a table are read on the same turn: the latest one that more than half of each row's runs reached. Everybody starts near 50 and drifts apart, so ratings from different turns do not compare. A finished game keeps its last rating.
- Runs that stopped before that turn are not rated. "Runs rated" shows how many were.
- Fewer than 3 games in a row prove little. To take out the luck of the map, start every run from the same turn-0 save. Runs that began on the same turn of the same map are always compared with each other, also when one of them was the new game that made the save.

## The other numbers

| Column | Meaning |
|---|---|
| Science, citizens, cities | The player's own figures on the turn of the comparison, or the last turn before it that has them. Science is per turn. Rivals do not count here |
| Turn ends refused | How many times per turn the game said that something had to be settled first |
| Orders per turn, orders refused | Commands that change the game, and the share that the game did not accept |
| Tokens per turn | Input (with cached) and output tokens. `~` marks a figure that is not exact, for example because a session was cut off before it reported |
| Cost | At API prices, as the harness reports it. `>` means that at least one session did not report. Codex reports no cost |
| Agent starts, game restarts | How often the driver had to start the harness or Civ V |

## Quick checks for test runs

`python -m scorecard.checkup RUN...` says whether a test run is healthy and where the play drops off. It is not the rating. It needs only the game log, no game and no LLM.

- **Benchmarks.** What a run should have by turns 25, 40, 50, 75 and 100 on quick speed: cities, citizens, workers, production, science, and finished units and buildings. Slower speeds stretch the turns. The numbers are floors, in `python/scorecard/benchmarks.py`. Science and citizens start from what good players report, at about half or less. The others are judgement.
- **Activity in steps of 10 turns.** Orders that do something (without skip, sleep, fortify, alert and heal), refused orders, finished items, production switched before it was finished, and new cities. For units: fog of war cleared, next to the rival's, tiles stood on for the first time, units that stand still, units parked for 10 turns or more, units sent back and forth, and units lost. A drop-off is two steps that together are below half of the earlier level.
- **The ten extra turns.** A run falls short when it misses 4 of the 6 benchmarks, from turn 40 on. It then plays 10 more turns, so that the log shows how the failure develops. If it is still short then, a test run ends. Between two checks, the newest numbers count against the floors of the last check, so a run can catch up. `judge(log, speed)` in `checkup.py` tells a driver where a run stands.
- **The story.** For those ten turns the report shows the orders, what the game refused, and what the agent thought, said and wrote in its notes, as far as the harness logs it. `--story 30-45` shows any other turns, in full.

Fog of war needs a DLL that sends `revealed_tiles` with the demographics. Older logs have the number only for turns when the agent opened the map.

## Limits


- Logs from before `science_per_turn` was added have it only for the player. They are rated on the other stats, so a jump in science hardly shows there.
- DLLs from before the plain counts (`citizens`, `techs`) give only the screen's figures: population is then estimated, and techs are the rounded literacy percentage. Ratings from before and after that change differ a little.
- When a Codex session is resumed, its totals may include the earlier sessions, so its tokens are marked `~`.
- Logs from v1 can be read, but v1 recorded rivals only when the agent asked, so most have no rating.
