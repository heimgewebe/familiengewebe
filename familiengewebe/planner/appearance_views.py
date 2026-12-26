"""Personal presentation settings in the existing authenticated household."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from uuid import UUID
from django.views.decorators.http import require_http_methods

from .appearance import normalize_color, validate_themes, MAX_WARNING_MINUTES
from .models import Membership, Event, Task, ShoppingItem
from .services import membership, update_event, update_item
from .stale import stale_page
from .views import NOTICES


ENTRY_MODELS = {"event": Event, "task": Task, "shopping": ShoppingItem}


def _entry(request, member):
    kind, raw_id = request.GET.get("kind"), request.GET.get("id")
    if kind is None and raw_id is None:
        return None, None
    if kind not in ENTRY_MODELS or not raw_id:
        raise Http404
    try:
        pk = UUID(raw_id)
    except (ValueError, TypeError, AttributeError):
        raise Http404 from None
    model = ENTRY_MODELS[kind]
    rows = model.objects.filter(pk=pk, owner=member)
    if model is Event:
        rows = rows.filter(removed=False)
    return kind, get_object_or_404(rows)


@login_required
@require_http_methods(["GET", "POST"])
def appearance_settings(request, household_id):
    member = membership(request.user, household_id)
    kind, entry = _entry(request, member)
    error = ""
    if entry is not None:
        detail = reverse("event_detail", args=[household_id, entry.pk]) if kind == "event" else reverse(
            "item_detail", args=[household_id, kind, entry.pk])
    else:
        detail = ""
    if request.method == "POST":
        try:
            with transaction.atomic():
                # Bind to the authenticated membership, serialize palette edits,
                # never accept a member/user id from the submitted form.
                row = Membership.objects.select_for_update(no_key=True).get(
                    pk=member.pk, user=request.user, household_id=household_id, active=True)
                if not request.user.is_active:
                    raise Http404
                action = request.POST.get("action")
                if action == "entry" and entry is not None:
                    try:
                        revision = int(request.POST.get("revision", ""))
                        raw_minutes = request.POST.get("warning_minutes", "")
                        minutes = int(raw_minutes) if raw_minutes else None
                    except ValueError:
                        raise ValidationError("Ungültige Frist oder Revision.") from None
                    if not 1 <= revision < 2147483647 or (minutes is not None and not 1 <= minutes <= MAX_WARNING_MINUTES):
                        raise ValidationError("Ungültige Frist oder Revision.")
                    theme = request.POST.get("theme", "")
                    color = request.POST.get("color", "")
                    if theme:
                        if theme not in row.theme_colors:
                            raise ValidationError("Themenfarbe nicht gefunden.")
                        color = row.theme_colors[theme]
                    important = request.POST.get("important", "") == "yes"
                    changes = {"color": normalize_color(color), "important": important,
                               "warning_minutes": minutes}
                    if kind == "event":
                        changed = update_event(row, entry.pk, revision, changes)
                    else:
                        changed = update_item(row, ENTRY_MODELS[kind], entry.pk, revision, changes)
                    if not changed:
                        return stale_page(request, member, request.get_full_path())
                    return redirect(detail)
                elif entry is not None:
                    raise ValidationError("Ungültige Eintragsänderung.")
                elif action == "personal":
                    row.display_color = normalize_color(request.POST.get("color", ""))
                    row.save(update_fields=["display_color"])
                elif action in ("theme", "remove_theme"):
                    themes = dict(row.theme_colors)
                    name = request.POST.get("name", "").strip()
                    if action == "theme":
                        themes[name] = normalize_color(request.POST.get("color", ""))
                    else:
                        if name not in themes:
                            raise ValidationError("Themenfarbe nicht gefunden.")
                        del themes[name]
                    validate_themes(themes)
                    row.theme_colors = themes
                    row.save(update_fields=["theme_colors"])
                else:
                    raise ValidationError("Ungültige Änderung.")
            return redirect(reverse("appearance_settings", args=[household_id]) + "?notice=saved")
        except Membership.DoesNotExist:
            raise Http404 from None
        except ValidationError as exc:
            error = "; ".join(exc.messages)
            member.refresh_from_db()
    return render(request, "planner/appearance_settings.html",
                  {"household": member.household, "member": member, "section": "settings",
                   "notice": NOTICES.get(request.GET.get("notice")),
                   "appearance_error": error, "theme_items": sorted(member.theme_colors.items()),
                   "entry": entry, "entry_kind": kind, "detail_url": detail}, status=400 if error else 200)
