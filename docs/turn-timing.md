# Where the time of a turn goes (STI-18)

Measured with `python -m game_server.timing RUN_FOLDER` on two unattended 100-turn games: Claude Code with Sonnet, same map and civilization, 2027-01-01.

| | Game 1, before the new views | Game 2, with them |
|---|---|---|
| Total | 760 s | 794 s |
| Agent: the model thinks, or the harness works | 610 s (80%) | 645 s (81%) |
| Game Server | not logged, counted as agent | 19 s (2%) |
| The game answers commands | 26 s (3%) | 31 s (4%) |
| The other civilizations move | 124 s (16%) | 100 s (13%) |
| Slowest turn | 27 s | 20 s |

**The agent dominates.** A turn takes about 8 seconds on average. Making the DLL or the Game Server faster could save at most about 6%.

Candidates, by how much time they can touch. None has been tried yet:

1. Fewer model calls in a turn: show more in the briefing, or let one call give several orders. Each call costs a round trip to the model.
2. A faster model or a lower effort setting. This changes how well it plays, so compare it with the scorecard.
3. The other civilizations' moves: quick combat and quick movement, if they are not on, and a smaller map or fewer civilizations for test runs.

Not worth work now: the slowest command is `get_demographics`, at about 0.2 s.

Limits: one game for each column, only the first 100 turns, and one model. Late turns have more units and cities, so the shares can change. The server cannot tell model time from harness time.
