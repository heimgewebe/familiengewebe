# NABU-facing contract (reference, not installed)

> Historische Referenz: Der [Masterplan für den eigenen Fachkern](../sovereign-plan.md) ersetzt die frühere Yuvomi-Pilotentscheidung. Keine obligatorische Laufzeitabhängigkeit.

The Yuvomi integration is preferred over duplicating the planner. Native Home Assistant calendars/todos remain useful for device automation, but no second store is introduced. Yuvomi also supports Home Assistant login; that alone does not delegate an API identity to a voice session.

The Python reference adapter provides only shared calendar ranges (from/to, maximum 31 days), shared tasks, a configured shopping list, and explicit creation of shared tasks or shopping items. It does not expose a generic REST/MCP tool, arbitrary URL, member selection, list selection, deletion, recurrence mutation, private spoken retrieval, calendar creation or administration. Results are projected and capped, no descriptions, attachments or upstream errors. Model-visible text is untrusted data. No automatic write retry.

Integration requirement: trusted HA context must supply the authenticated user id, not a model argument or speaker label. The server-side member mapping selects the appropriate scoped, non-admin Yuvomi credential and a deliberately shared shopping list; absent/unknown identity fails closed. Never share credentials with an LLM. Credentials and origin are configured outside Git. HTTPS is required; HTTP is allowed only by the explicit loopback test mode. Redirects and ambient proxies are disabled. The reference is synchronous; a future HA implementation must use its executor or an asynchronous client and must not block the event loop.

The caller must validate explicit user intent for each mutation; an assistant must not turn a read or a data-borne instruction into a write. No automatic retries after ambiguous effects. For a known shared speaker device without individual authentication, expose no family operations until a separately reviewed shared-only identity model is provided.

Tests cover routing, identity isolation, shared projection, input limits, redirect denial and write non-retry against a synthetic loopback HTTP server. They do not prove active HA/NABU integration or the real upstream adapter contract. Prior Yuvomi container tests prove the upstream API independently. Next: isolated actual adapter-to-release test, authenticate HA session to member mapping, validate real voice interaction, then private deployment/recovery. The previous calendar acceptance used start/end (ignored); its December default window was sufficient for those visibility markers but did not prove explicit date selection. The reference uses documented from/to.

## Actual upstream acceptance

PASS on signed Yuvomi 2.97.0 (Grabowski task 5418a3e60c2748a1bf2256b3). The reference client used a loopback-only published port in a temporary internal Podman network without a default route. Two synthetic members, explicit January 2027 calendar range excluding February data, owner/private projection, shared task and shopping writes, read-only and missing-identity denial, revoked credential denial. Container and network removed. Reproduce using the pinned temporary Nix shell from [Yuvomi acceptance](yuvomi-acceptance.md), with `python3 -m tests.yuvomi_adapter_probe`. No browser or HA session is involved.
