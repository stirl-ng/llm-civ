# TODO

The work order is in [`target-architecture.md`](target-architecture.md#build-order). Items here are smaller items that fit into that order.

## Game Bridge (DLL)

- Protocol v2: TCP transport, version + handshake, remove `session_id` from all payloads (`CvGame.cpp`, `GetSessionId()` in `GameStatePipe.cpp`).
- Deals that the agent puts together itself, demands and requests to a leader, vassalage, spies, and keeping open questions and offers over a reload (see "Still open" in `docs/information-gaps.md`).


## Game Server views

- All other gaps: `docs/information-gaps.md`.
