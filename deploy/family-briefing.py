#!/usr/bin/env python3
"""Native host delivery. No personal titles, topic values or response bodies in logs."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def render(member_id, period):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", member_id) or int(member_id) > 2**63 - 1:
        raise ValueError("Invalid briefing recipient.")
    result = subprocess.run(
        ["docker", "compose", "--project-directory", "/opt/familiengewebe",
         "-p", "familiengewebe", "--env-file", "/etc/familiengewebe/runtime.env",
         "exec", "-T", "app", "python", "manage.py", "family_briefing",
         "--member-id", member_id, "--period", period],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=False)
    if result.returncode or len(result.stdout) > 4096:
        raise RuntimeError("Briefing generation failed.")
    message = json.loads(result.stdout)
    if (set(message) != {"title", "body", "date", "click"}
            or not all(isinstance(v, str) for v in message.values())
            or message["title"] not in ("Familiengewebe: Morgenbriefing",
                                       "Familiengewebe: Abendbriefing")
            or len(message["body"].encode("utf-8")) > 2048
            or not re.fullmatch(r"https://[A-Za-z0-9][A-Za-z0-9.-]*/\?briefing_date=\d{4}-\d{2}-\d{2}",
                                message["click"])):
        raise ValueError("Invalid briefing payload.")
    return message


def publish(topic, message, *, opener=None):
    # Existing ntfy.sh convention: long opaque topic, never pass it in argv.
    if not re.fullmatch(r"[-_A-Za-z0-9]{32,64}", topic):
        raise ValueError("Invalid ntfy topic.")
    headers = {"Title": message["title"], "Click": message["click"],
               "Content-Type": "text/plain; charset=utf-8"}
    if "sequence_id" in message:
        if not re.fullmatch(r"fg-[a-f0-9]{32}", message["sequence_id"]):
            raise ValueError("Invalid change sequence.")
        headers["X-Sequence-ID"] = message["sequence_id"]
    request = Request("https://ntfy.sh/" + topic,
                      data=message["body"].encode("utf-8"), method="POST", headers=headers)
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=15) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError("Notification not accepted.")
        return int(response.status)


def change_command(member_id, *args):
    if not re.fullmatch(r"[1-9][0-9]{0,18}", member_id) or int(member_id) > 2**63 - 1:
        raise ValueError("Invalid change recipient.")
    result = subprocess.run(
        ["docker", "compose", "--project-directory", "/opt/familiengewebe",
         "-p", "familiengewebe", "--env-file", "/etc/familiengewebe/runtime.env",
         "exec", "-T", "app", "python", "manage.py", "family_changes",
         "--member-id", member_id, *args],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=False)
    if result.returncode or len(result.stdout) > 4096:
        raise RuntimeError("Change command failed.")
    return json.loads(result.stdout)


def deliver_changes(config, *, dry_run=False):
    # Explicit, local, per-member routing; no implicit topic reuse.
    if not isinstance(config, dict) or not 1 <= len(config) <= 32:
        raise ValueError("Invalid change destinations.")
    for member_id, topic in config.items():
        if (not re.fullmatch(r"[1-9][0-9]{0,18}", member_id) or int(member_id) > 2**63 - 1
                or not isinstance(topic, str) or not re.fullmatch(r"[-_A-Za-z0-9]{32,64}", topic)):
            raise ValueError("Invalid change destination.")
    if len(set(config.values())) != len(config):
        raise ValueError("Destinations must be distinct.")
    failures = 0
    delivered = 0
    for member_id, topic in config.items():
        try:
            message = change_command(member_id)
            if message == {"generations": []}:
                continue
            if (set(message) != {"generations", "sequence_id", "title", "body", "click"}
                    or not isinstance(message["generations"], list)
                    or not 1 <= len(message["generations"]) <= 3
                    or any(str(UUID(g)) != g for g in message["generations"])
                    or len(set(message["generations"])) != len(message["generations"])
                    or message["title"] != "Familiengewebe"
                    or message["body"] != "Es gibt neue Änderungen. Familiengewebe öffnen."
                    or not re.fullmatch(r"https://[A-Za-z0-9][A-Za-z0-9.-]*/", message["click"])
                    or not re.fullmatch(r"fg-[a-f0-9]{32}", message["sequence_id"])):
                raise ValueError("Invalid change payload.")
            if dry_run:
                continue
            publish(topic, message)
            # Exact generations only: concurrent newer changes remain queued.
            args = [arg for generation in message["generations"] for arg in ("--ack", generation)]
            if change_command(member_id, *args) != {"acknowledged": True}:
                raise RuntimeError("Change acknowledgement failed.")
            delivered += 1
        except Exception:
            failures += 1
    return delivered, failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("period", choices=("morning", "evening", "changes"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
        if args.period == "changes":
            config = json.loads((credentials / "recipients").read_text(encoding="utf-8"))
            delivered, failures = deliver_changes(config, dry_run=args.dry_run)
            if delivered or failures:
                print(f"Familiengewebe change delivery: accepted={delivered}, failed={failures}")
            return int(bool(failures))
        member = (credentials / "member-id").read_text(encoding="utf-8").strip()
        message = render(member, args.period)
        if args.dry_run:
            print(message["title"] + "\n" + message["body"])
            return 0
        topic = (credentials / "ntfy-topic").read_text(encoding="utf-8").strip()
        status = publish(topic, message)
        print(f"Familiengewebe briefing accepted by ntfy: HTTP {status}")
        return 0
    except Exception:
        # In particular, HTTP/URL errors may include the private topic.
        print("Familiengewebe briefing failed; inspect local configuration and service status.",
              file=__import__("sys").stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
