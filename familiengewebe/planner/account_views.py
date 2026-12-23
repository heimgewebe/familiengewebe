"""A member's own name and password; no access to other accounts."""
from django import forms
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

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


@sensitive_post_parameters()
@login_required
@require_http_methods(["GET", "POST"])
def account(request, household_id):
    member = membership(request.user, household_id)
    user = request.user
    name = NameForm(initial={"first_name": user.first_name})
    password = OwnPasswordForm(user)
    problem, status = "", 200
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
                problem, status = "Zu viele Versuche. Bitte in einer Minute erneut versuchen.", 429
            else:
                password = OwnPasswordForm(user, request.POST)
                if password.is_valid():
                    password.save()
                    update_session_auth_hash(request, user)
                    return redirect(request.path + "?notice=password")
        else:
            problem = "Ungültige Aktion."
    members = Membership.objects.filter(household=member.household, active=True, user__is_active=True)
    return render(request, "planner/account.html", {
        "household": member.household, "section": "settings", "problem": problem,
        "notice": NOTICES.get(request.GET.get("notice")), "name_form": name, "password_form": password,
        "members": members.select_related("user").order_by("pk"), "member_id": member.pk}, status=status)
