# TODO

The work order is in [`target-architecture.md`](target-architecture.md#build-order). Items here are smaller items that fit into that order.

## Game Bridge (DLL)

- Build and test `PipeViews.cpp` (foreign units, unit actions, city screen, diplomacy...): build, `pytest dlltest -v --update-snapshots` on `dlltest_base`, and replace the hand-drafted schemas of its replies.
- Protocol v2: TCP transport, version + handshake, remove `session_id` from all payloads (`CvGame.cpp`, `GetSessionId()` in `GameStatePipe.cpp`).
- Deals with other civilizations that the agent starts, peace, friendship, denouncing and spies (see "Still open" in `docs/information-gaps.md`).

## Game Server views

- All other gaps: `docs/information-gaps.md`.
