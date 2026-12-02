# Read-only CalDAV feasibility and device access probe

This is an isolated proof, not an installed or production-ready service.

- `bash tests/planner_caldav_probe.sh`: fresh private SQLite database.
- `bash tests/planner_caldav_probe.sh --postgres`: fresh Unix-socket-only PostgreSQL cluster using the existing PostgreSQL probe harness.
- `nix develop --command python -m tests.planner_postgres_probe`: domain tests and independent dump/restore, including valid and revoked device credentials.

Both DAV variants verify the Radicale 3.9.2 wheel SHA-256, use pinned Nix dependencies and vdirsyncer 0.20.0, bind an ephemeral HTTP loopback listener and remove all synthetic data. The PostgreSQL variant rejects any existing database and requires the exact private disposable data directory.

The adapter queries the Familiengewebe domain directly. Shared occurrences only; read-only rights, stable resource identity, scoped stateless sync tokens, live membership and device revocation, and an independent client's create/update/delete propagation are tested. No server-side mirror or DAV write authority.

Device access is persisted by migration 0004 and the internal calendar_devices service. One randomly generated 256-bit capability per device, stored only as a domain-separated SHA-256 digest; no public enrollment route, no plaintext storage in the application database, no shared password or credential cache. A device is tied to one membership and fixed shared-read scope. Issue/revoke require the member's own active user. Explicit device revocation is terminal through the service. Deactivating a membership or user denies access while inactive; reactivation may restore access to a device not explicitly revoked. Existing requests already admitted may finish. Downloaded client data cannot be remotely revoked.

PostgreSQL storage transactions are read-only repeatable-read. A second connection commits a concurrent event change while the first transaction retains its original snapshot; the next transaction sees the update. Actual DAV and vdirsyncer operations pass on both databases. A restored dump preserves active/revoked device state as of that snapshot. Older backups can contain still-valid historical credentials: production recovery admission must invalidate all recovered device credentials (or enforce a separately durable revocation epoch) before reopening external access.

Remaining before production: authenticated enrollment and revocation UI, TLS/reverse proxy, rate limits and authorization under concurrent requests, stable modification timestamps, sync-token lifecycle and client fallback (including empty collections), correct conditional HTTP GET (upstream currently returns 200 for matching If-None-Match), packaging/license review, actual Apple Calendar and DAVx5 tests. State-hash tokens have no persisted delta history; changed snapshots require full resync. Do not deploy the synthetic WSGI server.

Evidence: source 3438f0614e4f001953674e9d7b6b5bca692e8069; original 5141fac5bae74eeaabfb2875; device model and tests 02c16741236e44c6b601218f; combined PostgreSQL/DAV/restore task 7590198550af4e4db67a1eb0, terminal receipt b79a9f6c0b33ac8141aa26b7bfc2338275484a5445d6522ceb8eb11e30e9a179.
