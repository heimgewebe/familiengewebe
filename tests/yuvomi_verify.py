"""Verify the exact signed upstream image before any executable use."""
import json
import subprocess
import shutil

IMAGE = "ghcr.io/ulsklyc/yuvomi@sha256:21c3670c7b854e713e16c40353f2cdc14a7c3ae19b91b7e9d08c7bef44c3b823"
IDENTITY = "https://github.com/ulsklyc/yuvomi/.github/workflows/docker-publish.yml@refs/tags/v2.97.0"
ISSUER = "https://token.actions.githubusercontent.com"

def verify_image():
    for tool in ("cosign", "podman"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} missing; use the documented pinned temporary Nix shell")
    result = subprocess.run(["cosign", "verify", "--certificate-identity", IDENTITY,
        "--certificate-oidc-issuer", ISSUER, IMAGE],
        check=True, capture_output=True, text=True, timeout=90)
    if not json.loads(result.stdout):
        raise RuntimeError("No verified signatures")
    print("Release image signature verified", flush=True)
    subprocess.run(["podman", "pull", IMAGE], check=True, timeout=240)
