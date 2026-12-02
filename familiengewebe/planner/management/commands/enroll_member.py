from django.contrib.auth import get_user_model, password_validation
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from getpass import getpass
from ...models import Household, Membership


class Command(BaseCommand):
    help = "Create a household or enroll one new ordinary member (local operator only)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--new-household")
        group.add_argument("--household-id")

    def handle(self, *args, **options):
        User = get_user_model()
        if User.objects.filter(username=options["username"]).exists():
            raise CommandError("Username already exists")
        user = User(username=options["username"])
        try:
            user.full_clean(exclude=["password"])
            if options["new_household"] is not None:
                household = Household(name=options["new_household"].strip())
                household.full_clean()
            else:
                try:
                    household = Household.objects.get(pk=options["household_id"])
                except (Household.DoesNotExist, ValidationError):
                    raise CommandError("Unknown household") from None
            phrase = getpass("Password: ")
            if phrase != getpass("Repeat password: "):
                raise CommandError("Passwords differ")
            password_validation.validate_password(phrase, user)
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from None
        user.set_password(phrase)
        try:
            with transaction.atomic():
                user.save()
                if options["new_household"] is not None:
                    household.save()
                else:
                    try:
                        household = Household.objects.get(pk=household.pk)
                    except Household.DoesNotExist:
                        raise CommandError("Unknown household") from None
                Membership.objects.create(user=user, household=household)
        except IntegrityError:
            raise CommandError("Enrollment conflicted with another database write") from None
        self.stdout.write(f"Member enrolled; household ID: {household.pk}")
