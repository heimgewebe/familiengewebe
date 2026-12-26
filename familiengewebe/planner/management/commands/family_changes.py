"""Read or acknowledge coalesced change markers for one configured recipient."""
import hashlib
import json
import re
from datetime import timedelta
from uuid import UUID
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone
from ...models import ChangeNotice, Membership


class Command(BaseCommand):
    help = "Render a generic change notification or acknowledge exact accepted markers."

    def add_arguments(self, parser):
        parser.add_argument("--member-id", required=True, type=int)
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--ack", action="append", type=UUID)
        group.add_argument("--claim-reminders", action="store_true")

    def handle(self, *args, **options):
        member_id = options["member_id"]
        if member_id < 1:
            raise CommandError("Invalid change recipient.")
        if options["ack"] is not None:
            generations = options["ack"]
            if not 1 <= len(generations) <= 3 or len(set(generations)) != len(generations):
                raise CommandError("Invalid acknowledgement.")
            ChangeNotice.objects.filter(member_id=member_id, generation__in=generations).delete()
            self.stdout.write('{"acknowledged":true}')
            return
        member = Membership.objects.filter(pk=member_id, active=True, user__is_active=True).first()
        if member is None:
            self.stdout.write('{"generations":[]}')
            return
        if options["claim_reminders"]:
            # Only the host sender claims. Hourly is enough to tell the member it is alive.
            now = timezone.now()
            Membership.objects.filter(pk=member_id).filter(
                Q(push_checked_at__isnull=True) | Q(push_checked_at__lt=now - timedelta(hours=1))
            ).update(push_checked_at=now)
        categories = [key for key in ("events", "tasks", "shopping") if getattr(member, "notify_" + key)]
        rows = ChangeNotice.objects.filter(member=member, category__in=categories,
            queued_at__gte=timezone.now() - timedelta(hours=24)).order_by("category")
        generations = [str(generation) for generation in rows.values_list("generation", flat=True)]
        if not generations and not options["claim_reminders"]:
            self.stdout.write('{"generations":[]}')
            return
        hosts = settings.ALLOWED_HOSTS
        if (len(hosts) != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", hosts[0])
                or hosts[0].endswith(".")):
            raise CommandError("One explicit production hostname required.")
        if options["claim_reminders"]:
            from ...reminders import claim
            if claim(member_id, timezone.now()):
                from uuid import uuid4
                self.stdout.write(json.dumps({"generations": [], "sequence_id": "fg-" + uuid4().hex,
                    "title": "Familiengewebe", "body": "Erinnerung. Familiengewebe öffnen.",
                    "click": f"https://{hosts[0]}/"}, ensure_ascii=False))
                # Leave unrelated coalesced changes queued for the next tick.
                return
            if not generations:
                self.stdout.write('{"generations":[]}')
                return
        # Stable across retries of the same snapshot; no membership or entry ID.
        sequence = "fg-" + hashlib.sha256(":".join(generations).encode()).hexdigest()[:32]
        result = {"generations": generations, "sequence_id": sequence,
                  "title": "Familiengewebe", "body": "Es gibt neue Änderungen. Familiengewebe öffnen.",
                  "click": f"https://{hosts[0]}/"}
        self.stdout.write(json.dumps(result, ensure_ascii=False))
