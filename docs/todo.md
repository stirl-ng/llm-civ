# TODO

The work order is in [`target-architecture.md`](target-architecture.md#build-order). Items here are smaller items that fit into that order.

## Game Bridge (DLL)

- Protocol v2: TCP transport, version + handshake, remove `session_id` from all payloads (`CvGame.cpp`, `GetSessionId()` in `GameStatePipe.cpp`).
- Deals with other civilizations that the agent starts, peace, friendship, denouncing and spies (see "Still open" in `docs/information-gaps.md`).

- Turn timing (STI-18): run `python -m game_server.timing` on the first real multi-turn game, and write down which part dominates and what to speed up. Model time and harness time are one number, because the server cannot tell them apart.

## Game Server views

- All other gaps: `docs/information-gaps.md`.
