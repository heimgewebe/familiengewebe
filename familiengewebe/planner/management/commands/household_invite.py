"""Terminal fallback; members can also invite from their account page."""
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError

from ...invitations import issue, revoke


class Command(BaseCommand):
    help = "Create or revoke the household's single-use invitation. No email."

    def add_arguments(self, parser):
        parser.add_argument("household_id", type=UUID)
        parser.add_argument("--revoke", action="store_true")

    def handle(self, *args, **options):
        if options["revoke"]:
            if not revoke(options["household_id"]):
                raise CommandError("Unbekannter Haushalt.")
            self.stdout.write("Kein ausstehender Code für diesen Haushalt.")
            return
        if not self.stdout.isatty():
            raise CommandError("Einladungscode nur im persönlichen Terminal anzeigen.")
        code = issue(options["household_id"])
        if not code:
            raise CommandError("Unbekannter Haushalt.")
        self.stdout.write("Einmalig, 30 Minuten gültig. Nur persönlich weitergeben:")
        self.stdout.write(code)
