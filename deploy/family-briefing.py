#!/usr/bin/env python3
"""Native host delivery. No personal titles, topic values or response bodies in logs."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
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


BRIEFING_ORIGIN = "https://ntfy.sh"
CHANGE_ORIGIN = "http://127.0.0.1:18084"


def validate_destination(destination):
    if (not isinstance(destination, dict) or set(destination) - {"briefing"} != {"topic", "username", "token"}
            or type(destination.get("briefing", False)) is not bool
            or not all(isinstance(destination[key], str) for key in ("topic", "username", "token"))
            or not re.fullmatch(r"[-_A-Za-z0-9]{32,64}", destination["topic"])
            or not re.fullmatch(r"[-_.A-Za-z0-9]{1,64}", destination["username"])
            or not re.fullmatch(r"tk_[A-Za-z0-9]{29}", destination["token"])):
        raise ValueError("Invalid authenticated change destination.")


def validate_destinations(config):
    if not isinstance(config, dict) or not 1 <= len(config) <= 32:
        raise ValueError("Invalid change destinations.")
    for member_id, destination in config.items():
        if (not isinstance(member_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", member_id)
                or int(member_id) > 2**63 - 1):
            raise ValueError("Invalid change recipient.")
        validate_destination(destination)
        if destination["username"] != "family-send-" + member_id:
            raise ValueError("Notification sender is not bound to member.")
    for field in ("topic", "username", "token"):
        values = [destination[field] for destination in config.values()]
        if field == "username":
            values = [value.casefold() for value in values]
        if len(set(values)) != len(values):
            raise ValueError("Recipient accounts, topics and tokens must be distinct.")


def require_sender_account(destination, opener):
    """Check the local native account; the broker itself owns topic ACLs."""
    request = Request(CHANGE_ORIGIN + "/v1/account", method="GET",
                      headers={"Authorization": "Bearer " + destination["token"],
                               "Accept": "application/json", "Cache-Control": "no-cache"})
    with opener.open(request, timeout=15) as response:
        if response.status != 200:
            raise RuntimeError("Notification account unavailable.")
        raw = response.read(262145)
    if len(raw) > 262144:
        raise ValueError("Oversized notification account response.")
    account = json.loads(raw)
    if (not isinstance(account, dict) or account.get("username") != destination["username"]
            or account.get("role") != "user"):
        raise ValueError("Notification account identity mismatch.")


def require_read_denied(path, opener, token=None):
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    try:
        with opener.open(Request(path, headers=headers), timeout=15):
            pass
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status not in (401, 403):
            raise RuntimeError("Notification access denial not verified.") from None
    else:
        raise RuntimeError("Unexpected notification read access.")


def verify_recipients(config, *, opener=None):
    """Read-only sender/anonymous probe. Recipient and write ACLs are separate."""
    validate_destinations(config)
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    for destination in config.values():
        require_sender_account(destination, opener)
        path = CHANGE_ORIGIN + "/" + destination["topic"] + "/auth"
        require_read_denied(path, opener, destination["token"])
        require_read_denied(path, opener)


def publish(topic, message, *, opener=None, destination=None):
    # Existing ntfy.sh convention: long opaque topic, never pass it in argv.
    if not re.fullmatch(r"[-_A-Za-z0-9]{32,64}", topic):
        raise ValueError("Invalid ntfy topic.")
    headers = {"Title": message["title"], "Click": message["click"],
               "Content-Type": "text/plain; charset=utf-8"}
    opener = opener or build_opener(ProxyHandler({}), NoRedirect())
    origin = BRIEFING_ORIGIN
    if "sequence_id" in message or destination is not None:
        if "sequence_id" in message:
            if not re.fullmatch(r"fg-[a-f0-9]{32}", message["sequence_id"]):
                raise ValueError("Invalid change sequence.")
            headers["X-Sequence-ID"] = message["sequence_id"]
        validate_destination(destination)
        if destination["topic"] != topic:
            raise ValueError("Notification destination mismatch.")
        # The private local ntfy broker enforces native deny-all and write-only ACLs.
        # Never send these credentials to the public briefing provider.
        origin = CHANGE_ORIGIN
        headers["Authorization"] = "Bearer " + destination["token"]
    request = Request(origin + "/" + topic,
                      data=message["body"].encode("utf-8"), method="POST", headers=headers)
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


def valid_change_body(body):
    # Old app images can still supply the generic form during an update or
    # rollback. Details are accepted only in the authenticated private path.
    if not isinstance(body, str) or not 1 <= len(body.encode("utf-8")) <= 2048:
        return False
    if body == "Es gibt neue Änderungen. Familiengewebe öffnen.":
        return True
    if not body.startswith("Änderungen:\n") or not body.endswith("\nFamiliengewebe öffnen."):
        return False
    lines = body.split("\n")
    return (3 <= len(lines) <= 23
            and all(line and not any(ord(ch) < 32 or ord(ch) == 127 for ch in line)
                    for line in lines))


def deliver_changes(config, *, dry_run=False):
    # The legacy topic-only map is intentionally rejected.
    validate_destinations(config)
    failures = 0
    delivered = 0
    opener = build_opener(ProxyHandler({}), NoRedirect())
    for member_id, destination in config.items():
        try:
            if not dry_run:
                # Claiming reserves a reminder and tells the member that the sender
                # works. Do neither while the broker is down or rejects the token.
                require_sender_account(destination, opener)
            message = change_command(member_id) if dry_run else change_command(member_id, "--claim-reminders")
            if message == {"generations": []}:
                continue
            reminder = (message.get("body") == "Erinnerung. Familiengewebe öffnen."
                        and message.get("generations") == [])
            if (set(message) != {"generations", "sequence_id", "title", "body", "click"}
                    or not isinstance(message["generations"], list)
                    or (not reminder and not 1 <= len(message["generations"]) <= 4)
                    or any(str(UUID(g)) != g for g in message["generations"])
                    or len(set(message["generations"])) != len(message["generations"])
                    or message["title"] != "Familiengewebe"
                    or (not reminder and not valid_change_body(message["body"]))
                    or not re.fullmatch(r"https://[A-Za-z0-9][A-Za-z0-9.-]*/", message["click"])
                    or not re.fullmatch(r"fg-[a-f0-9]{32}", message["sequence_id"])):
                raise ValueError("Invalid change payload.")
            if dry_run:
                continue
            publish(destination["topic"], message, destination=destination)
            # Exact generations only: concurrent newer changes remain queued.
            args = [arg for generation in message["generations"] for arg in ("--ack", generation)]
            if args and change_command(member_id, *args) != {"acknowledged": True}:
                raise RuntimeError("Change acknowledgement failed.")
            delivered += 1
        except Exception:
            failures += 1
    return delivered, failures


def deliver_private_briefings(config, period, first_member, *, dry_run=False):
    """Members who chose the overview get it only through the private broker."""
    if not config:
        return 0, 0
    validate_destinations(config)
    delivered = failures = 0
    for member_id, destination in config.items():
        # The first recipient keeps the existing transport and gets no second copy.
        if not destination.get("briefing") or member_id == first_member:
            continue
        try:
            message = render(member_id, period)
            if not dry_run:
                publish(destination["topic"], message, destination=destination)
                delivered += 1
        except Exception:
            failures += 1
    return delivered, failures


def deliver_first_briefing(credentials, member, period, *, dry_run=False):
    message = render(member, period)
    if dry_run:
        print(message["title"] + "\n" + message["body"])
        return
    topic = (credentials / "ntfy-topic").read_text(encoding="utf-8").strip()
    status = publish(topic, message)
    print(f"Familiengewebe briefing accepted by ntfy: HTTP {status}")


def read_recipients(credentials):
    return json.loads((credentials / "recipients").read_text(encoding="utf-8"),
                      object_pairs_hook=unique_object)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate recipient configuration key.")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("period", choices=("morning", "evening", "changes"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verify-recipients", action="store_true")
    args = parser.parse_args()
    try:
        credentials = Path(os.environ["CREDENTIALS_DIRECTORY"])
        if args.verify_recipients and (args.period != "changes" or args.dry_run):
            raise ValueError("Invalid recipient verification mode.")
        if args.period == "changes":
            config = read_recipients(credentials)
            if args.verify_recipients:
                verify_recipients(config)
                print("Familiengewebe local sender identities and denied reads verified; no messages sent")
                return 0
            delivered, failures = deliver_changes(config, dry_run=args.dry_run)
            if delivered or failures:
                print(f"Familiengewebe change delivery: accepted={delivered}, failed={failures}")
            return int(bool(failures))
        member = (credentials / "member-id").read_text(encoding="utf-8").strip()
        first_failed = False
        try:
            deliver_first_briefing(credentials, member, args.period, dry_run=args.dry_run)
        except Exception:
            first_failed = True
        # Independent recipients: neither failure may silence the other one.
        config = read_recipients(credentials) if (credentials / "recipients").exists() else {}
        delivered, failures = deliver_private_briefings(config, args.period, member, dry_run=args.dry_run)
        if delivered or failures:
            print(f"Familiengewebe private briefing delivery: accepted={delivered}, failed={failures}")
        if first_failed:
            raise RuntimeError("Briefing delivery failed.")
        return int(bool(failures))
    except Exception:
        # In particular, HTTP/URL errors may include the private topic.
        print("Familiengewebe briefing failed; inspect local configuration and service status.",
              file=__import__("sys").stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
