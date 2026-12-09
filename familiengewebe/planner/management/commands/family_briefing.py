"""Render one explicitly configured member's briefing; no network or writes."""
import json
import re
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from ...briefing import build_briefing
from ...models import Membership


class Command(BaseCommand):
    help = "Render a personal, numeric morning or evening briefing as JSON."

    def add_arguments(self, parser):
        parser.add_argument("--member-id", required=True, type=int)
        parser.add_argument("--period", required=True, choices=("morning", "evening"))

    def handle(self, *args, **options):
        try:
            member = Membership.objects.select_related("household").get(
                pk=options["member_id"], active=True, user__is_active=True)
        except Membership.DoesNotExist:
            raise CommandError("Briefing recipient not active.") from None
        hosts = settings.ALLOWED_HOSTS
        if (len(hosts) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", hosts[0])
                or hosts[0].endswith(".")):
            raise CommandError("One explicit production hostname required.")
        try:
            result = build_briefing(member, options["period"])
        except (ValueError, OverflowError):
            raise CommandError("Briefing could not be calculated.") from None
        result["click"] = f"https://{hosts[0]}/?briefing_date={result['date']}"
        self.stdout.write(json.dumps(result, ensure_ascii=False))
