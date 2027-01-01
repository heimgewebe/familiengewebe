"""Run on an isolated restored database before reopening any user access."""
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from familiengewebe.planner.models import (
    ButlerDeviceGrant, ButlerTurn, CalendarDevice, ChangeNotice, Household,
)


class Command(BaseCommand):
    help = "Invalidate all recovered sessions and device access before restore admission."

    def add_arguments(self, parser):
        parser.add_argument("--confirm-restored-database", action="store_true")

    def handle(self, *args, **options):
        if not options["confirm_restored_database"]:
            raise CommandError("Run only against an isolated restored database; explicit confirmation required.")
        with transaction.atomic():
            sessions, _ = Session.objects.all().delete()
            Household.objects.filter(join_digest__isnull=False).update(join_digest=None, join_until=None)
            # Restored delivery markers do not represent new live changes.
            ChangeNotice.objects.all().delete()
            ButlerTurn.objects.filter(
                status__in=[
                    ButlerTurn.Status.PENDING,
                    ButlerTurn.Status.NEEDS_CLARIFICATION,
                    ButlerTurn.Status.NEEDS_CONFIRMATION,
                    ButlerTurn.Status.CONFIRMED,
                ]
            ).update(status=ButlerTurn.Status.CANCELLED, pending_action=None, audio_data=None)
            # EXECUTING is committed atomically with the domain receipt.
            # Preserve the exact operation binding for receipt-only recovery
            # after fresh device enrollment; never label a committed effect cancelled.
            ButlerTurn.objects.exclude(status=ButlerTurn.Status.EXECUTING).filter(
                pending_action__isnull=False
            ).update(pending_action=None)
            ButlerTurn.objects.filter(audio_data__isnull=False).update(audio_data=None)
            ButlerDeviceGrant.objects.all().delete()
            devices = CalendarDevice.objects.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        self.stdout.write(f"Invalidated restored sessions={sessions}, devices={devices}")
