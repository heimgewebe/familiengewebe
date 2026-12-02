# Read-only CalDAV feasibility probe

This is an isolated proof, not an installed or production-ready service. Run
`bash tests/planner_caldav_probe.sh` from the exact candidate checkout. It
creates a fresh private SQLite database, verifies the Radicale 3.9.2 wheel
SHA-256, uses pinned Nix dependencies and vdirsyncer 0.20.0, binds an ephemeral
HTTP loopback listener and removes all synthetic data after completion.

The adapter queries the Familiengewebe domain directly. It exposes shared
occurrences only; read-only rights, stable resource identity, scoped stateless
sync tokens, live membership revocation and an independent client's
create/update/delete propagation are tested. No server-side calendar mirror
or DAV write authority exists. Credentials are process-local synthetic values.

Limitations before production: real persistent revocable device credentials,
PostgreSQL consistent snapshots, authorization and rate-limit tests under
concurrency, stable modification timestamps, sync-token lifecycle and client
fallback verification (including empty collections), correct conditional HTTP
GET (the current upstream response is 200 for matching If-None-Match), secure
TLS/reverse proxy, native Apple Calendar and DAVx5 tests, packaging and license
review. The state-hash token has no persisted delta history; unchanged
snapshots return empty changes and changed snapshots require full resync.
Already downloaded data cannot be remotely revoked from a client. No production
deployment or access to personal calendar files.

Original completed evidence: Grabowski task 4bd3120fcb124af9af8fb8da, source
3438f0614e4f001953674e9d7b6b5bca692e8069, receipt
04e523ec7ff7534440630814fcf22aba370e096a1b558e3ef1ed237119c68937.
