"""The application has no administrator role for household members."""
from base64 import b32encode
from datetime import timedelta
from secrets import token_bytes
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ...joining import digest
from ...models import Household


class Command(BaseCommand):
    help = "Create or revoke the household's single-use invitation. No email."

    def add_arguments(self, parser):
        parser.add_argument("household_id", type=UUID)
        parser.add_argument("--revoke", action="store_true")

    def handle(self, *args, **options):
        household = Household.objects.filter(pk=options["household_id"])
        if options["revoke"]:
            if not household.update(join_digest=None, join_until=None):
                raise CommandError("Unbekannter Haushalt.")
            self.stdout.write("Kein ausstehender Code für diesen Haushalt.")
            return
        if not self.stdout.isatty():
            raise CommandError("Einladungscode nur im persönlichen Terminal anzeigen.")
        code = b32encode(token_bytes(16)).decode().rstrip("=")
        until = timezone.now() + timedelta(minutes=30)
        if not household.update(join_digest=digest(code), join_until=until):
            raise CommandError("Unbekannter Haushalt.")
        self.stdout.write("Einmalig, 30 Minuten gültig. Nur persönlich weitergeben:")
        self.stdout.write("-".join(code[i:i + 5] for i in range(0, len(code), 5)))
