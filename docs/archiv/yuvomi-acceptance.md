# Yuvomi v2.97.0: isolated acceptance, 2 December 2026

> Historische Referenz: Der [Masterplan für den eigenen Fachkern](../sovereign-plan.md) ersetzt die frühere Yuvomi-Pilotentscheidung. Keine obligatorische Laufzeitabhängigkeit.

Upstream source `a49a0be55edaf7eb356302b1fe6bc30a1526df55`; signed OCI index `sha256:21c3670c7b854e713e16c40353f2cdc14a7c3ae19b91b7e9d08c7bef44c3b823`.
Release identity `https://github.com/ulsklyc/yuvomi/.github/workflows/docker-publish.yml@refs/tags/v2.97.0`, issuer `https://token.actions.githubusercontent.com`. Cosign verified one signature. The exact digest was pulled and tested.

## Proven results
- Rootless Podman, no container network, no host ports, no private or production data, dropped capabilities, no-new-privileges, read-only root filesystem.
- Two synthetic member logins and distinct user-bound integration credentials.
- Private task visible to owner, hidden from other user even via direct ID and status mutation. Read-only token cannot create tasks.
- Unrelated module access and credential creation denied to scoped assistant token.
- Shared task completion and shopping creation/read; private/shared calendar list isolation; revoked token denied.
- Encrypted backup downloaded, independent process restart with persistent synthetic data, new installation with different generated encryption key. Restore without source key refused; proper source key restores and re-encrypts to target key. Original login, calendar, task and shopping markers confirmed. Containers removed, temporary recovery directories removed.

Evidence: Grabowski tasks f7d89b52115f4a1a8a74ec90 (signature), 8694262b55eb4b9fb1010bc7 (API), c30ef75481ec4540ac21604f (recovery). These are isolated functional tests, not production admission.

## Reproduction
From the repository root, use Podman, Python and temporary tools from the existing pinned Nixpkgs input; do not activate a NixOS generation.

```sh
PIN='github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808?narHash=sha256-HzgjxrLY4AEc0044ZuM5CHbLSWLZgDlay1idmzvvpJs%3D'
nix --extra-experimental-features 'nix-command flakes' shell "${PIN}#cosign" --command python3 -m tests.yuvomi_api_probe
nix --extra-experimental-features 'nix-command flakes' shell "${PIN}#cosign" --command python3 -m tests.yuvomi_recovery_probe
```

These probes access the registry/signature service before running an offline container. They require a disposable local Podman environment without any prior familiengewebe-probe containers. Synthetic test credentials are generated inside the isolated probe; no real user credentials are accepted. A separate local image cache is not automatically removed. The recovery probe mounts only freshly created private test directories.

## Decision
Prefer Yuvomi as the candidate data authority and UI, subject to mobile user journey, narrow NABU adapter and independent private hosting admission. Freeze independent feature expansion of the local Python reference. Do not fork Yuvomi, mirror its database or bind a global administrator token to NABU. The existing public repository remains the integration and verification home. Before real family use: explicit individual identity, scope/visibility negative tests on actual configuration, no broad assistant access, off-host encrypted recovery including key retention, mobile acceptance, and secure private availability independent of the Heim-PC. No production changes have been made.

The later adapter probe verifies explicit non-default calendar ranges. Earlier direct probes have been corrected to use the documented from/to parameters so they remain reproducible outside December 2026.
