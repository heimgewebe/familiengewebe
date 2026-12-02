#!/usr/bin/env bash
# Isolated feasibility probe: no actual calendar data or public listeners.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
d="$(mktemp -d)"
trap 'rm -rf "$d"' EXIT
pin=github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808
dep="$(nix build --impure --no-link --print-out-paths --expr 'let p=import (builtins.getFlake "github:NixOS/nixpkgs/fa1373130d5a21c040a47c5dbe1913d59ed91808") { system="x86_64-linux"; }; in p.python313.withPackages (ps: [ ps.defusedxml ps.libpass ps.vobject ])')"
client="$(nix build --no-link --print-out-paths "$pin#vdirsyncer")"
export FAMILIENGEWEBE_LOCAL_DEMO=1 FAMILIENGEWEBE_PLANNER_DB="$d/db.sqlite3"
unset DJANGO_SETTINGS_MODULE
nix develop --command python -m tests.planner_caldav_probe "$dep" "$client"
