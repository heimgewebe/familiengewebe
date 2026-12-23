"""A member's own name and password, and inviting further members."""
from django import forms
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .invitations import issue, revoke
from .login import budget
from .models import Membership
from .services import membership
from .views import NOTICES

PASSWORD_HELP = "Mindestens 8 Zeichen, nicht nur Ziffern, kein gängiges Passwort."


class NameForm(forms.Form):
    first_name = forms.CharField(label="Dein Name", max_length=40, widget=forms.TextInput(
        attrs={"autocomplete": "given-name"}), help_text="So sehen dich die anderen im Haushalt.")


class OwnPasswordForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["old_password"].widget.attrs.pop("autofocus", None)
        self.fields["new_password1"].help_text = PASSWORD_HELP
        self.fields["new_password2"].help_text = ""


TOO_MANY = "Zu viele Versuche. Bitte in einer Minute erneut versuchen.", 429


def _invite(member, password):
    """The new code, or why there is none. An open session alone must not admit anyone."""
    if not budget.admit(member.user.get_username()):
        return "", *TOO_MANY
    if not member.user.check_password(password):
        return "", "Das Passwort stimmt nicht. Es wurde kein Code erzeugt.", 400
    return issue(member.household_id), "", 200


@sensitive_post_parameters()
@login_required
@require_http_methods(["GET", "POST"])
def account(request, household_id):
    member = membership(request.user, household_id)
    user = request.user
    name = NameForm(initial={"first_name": user.first_name})
    password = OwnPasswordForm(user)
    code, problem, status = "", "", 200
    if request.method == "POST":
        status = 400
        if request.POST.get("action") == "name":
            name = NameForm(request.POST)
            if name.is_valid():
                user.first_name = name.cleaned_data["first_name"]
                user.save(update_fields=["first_name"])
                return redirect(request.path + "?notice=saved")
        elif request.POST.get("action") == "password":
            # Same bound as signing in: an open session must not allow guessing.
            if not budget.admit(user.get_username()):
                problem, status = TOO_MANY
            else:
                password = OwnPasswordForm(user, request.POST)
                if password.is_valid():
                    password.save()
                    update_session_auth_hash(request, user)
                    return redirect(request.path + "?notice=password")
        elif request.POST.get("action") == "invite":
            # Shown in this response only; the database keeps just the digest.
            code, problem, status = _invite(member, request.POST.get("password", ""))
        elif request.POST.get("action") == "revoke_invite":
            revoke(member.household_id)
            return redirect(request.path + "?notice=uninvited")
        else:
            problem = "Ungültige Aktion."
    member.household.refresh_from_db()
    until = member.household.join_until
    members = Membership.objects.filter(household=member.household, active=True, user__is_active=True)
    return render(request, "planner/account.html", {
        "household": member.household, "section": "settings", "problem": problem,
        "invite_code": code, "invite_until": until if until and until > timezone.now() else None,
        "invite_failed": bool(problem) and request.POST.get("action") == "invite",
        "notice": NOTICES.get(request.GET.get("notice")), "name_form": name, "password_form": password,
        "members": members.select_related("user").order_by("pk"), "member_id": member.pk}, status=status)
