"""One short-lived invitation per household, issued locally by its operator."""
from hashlib import sha256

from django import forms
from django.contrib.auth import login
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .account_views import NameForm, PASSWORD_HELP
from .login import budget
from .models import Household, Membership


def digest(code):
    normalized = code.replace("-", "").replace(" ", "").upper()
    return sha256(normalized.encode()).hexdigest()


class CodeInput(forms.TextInput):
    """Readable while typing, but never sent back in a response."""
    def get_context(self, name, value, attrs):
        return super().get_context(name, None, attrs)


class JoinForm(UserCreationForm):
    code = forms.CharField(label="Einladungscode", max_length=48, widget=CodeInput(attrs={
        "autocomplete": "one-time-code", "autocapitalize": "characters", "spellcheck": "false", "autofocus": True}))
    first_name = NameForm.base_fields["first_name"]
    field_order = ["code", "first_name", "username", "password1", "password2"]

    class Meta(UserCreationForm.Meta):
        fields = ("first_name", "username")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs.pop("autofocus", None)
        self.fields["username"].widget.attrs["autocapitalize"] = "none"
        self.fields["username"].help_text = "Zum Anmelden, ohne Leerzeichen."
        self.fields["password1"].help_text = PASSWORD_HELP
        self.fields["password2"].help_text = ""


def _redeem(request, form):
    # Check before user validation so an invalid code reveals no account names.
    key = digest(request.POST.get("code", ""))
    if not budget.admit("join:" + key):
        return "Zu viele Versuche. Bitte in einer Minute erneut versuchen.", 429
    pending = Household.objects.filter(join_digest=key)
    invalid = "Code ungültig, abgelaufen oder bereits verwendet.", 400
    household_id = pending.filter(join_until__gt=timezone.now()).values_list("pk", flat=True).first()
    if not household_id:
        return invalid
    if not form.is_valid():
        return "", 400
    user = form.save(commit=False)
    try:
        with transaction.atomic():
            # Recheck at write time. Two concurrent requests cannot both claim
            # this code, even when the form was valid before replacement.
            if not pending.filter(pk=household_id, join_until__gt=timezone.now()).update(
                    join_digest=None, join_until=None):
                return invalid
            user.save()
            Membership.objects.create(household_id=household_id, user=user)
    except IntegrityError:
        return "Beitritt fehlgeschlagen. Prüfe den Benutzernamen und versuche es erneut.", 409
    login(request, user)
    return "", 302


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def join_household(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = JoinForm()
    message, status = "", 200
    if request.method == "POST":
        submitted = JoinForm(request.POST)
        message, status = _redeem(request, submitted)
        if status == 302:
            return redirect("home")
        if not message:
            form = submitted
            message = "Noch nicht beigetreten. Bitte die markierten Angaben korrigieren und den Code erneut eingeben."
    return render(request, "planner/join.html", {"form": form, "problem": message}, status=status)
