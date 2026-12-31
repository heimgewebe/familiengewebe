"""Session-authenticated web views for Familienchat and private Butler interaction."""
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .chat import (
    cancel_butler_turn, confirm_butler_turn, create_butler_turn, mark_read,
    member_butler_turns, post_message, recent_messages, serialize_butler_turn,
    serialize_message, share_butler_turn,
)
from .models import ButlerTurn
from .services import membership


def _wants_json(request):
    return "application/json" in request.headers.get("Accept", "") or request.headers.get("X-Requested-With") == "fetch"


def _chat_url(household_id, *, butler=False, notice=""):
    url = reverse("dashboard", args=[household_id]) + "?section=chat"
    if butler:
        url += "&butler=1"
    if notice:
        url += "&notice=" + notice
    return url


def chat_section_context(member, request):
    mark_read(member)
    messages, more = recent_messages(member)
    turns = member_butler_turns(member)
    return {
        "chat_messages": [serialize_message(row, member.household_id, member=member) for row in messages],
        "chat_rows": messages,
        "chat_more": more,
        "butler_open": request.GET.get("butler") in ("1", "voice"),
        "butler_voice": request.GET.get("butler") == "voice",
        "butler_turns": [serialize_butler_turn(t) for t in turns],
        "butler_turn_rows": turns,
    }


@login_required
@require_POST
def chat_send(request, household_id):
    member = membership(request.user, household_id)
    photo = request.FILES.get("photo")
    try:
        message = post_message(member, request.POST.get("body", ""), photo_upload=photo)
    except ValueError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(str(exc), status=400)
    if _wants_json(request):
        return JsonResponse({"message": serialize_message(message, household_id, member=member)}, status=201)
    return redirect(_chat_url(household_id))


@login_required
@require_GET
def chat_messages_json(request, household_id):
    member = membership(request.user, household_id)
    mark_read(member)
    rows, more = recent_messages(member)
    items = []
    for row in rows:
        item = serialize_message(row, household_id, member=member)
        if row.photo_id:
            item["photo_url"] = reverse("document_file", args=[household_id, row.photo_id])
        items.append(item)
    return JsonResponse({"messages": items, "more": more})


@login_required
@require_POST
def butler_ask(request, household_id):
    member = membership(request.user, household_id)
    audio = request.FILES.get("audio")
    context_id = (request.POST.get("context_message_id") or "").strip() or None
    try:
        turn = create_butler_turn(
            member,
            input_text=request.POST.get("input_text", ""),
            audio_upload=audio,
            context_message_id=context_id,
        )
    except ValueError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(str(exc), status=400)
    if _wants_json(request):
        return JsonResponse({"turn": serialize_butler_turn(turn)}, status=201)
    return redirect(_chat_url(household_id, butler=True))


@login_required
@require_GET
def butler_turn_status(request, household_id, turn_id):
    member = membership(request.user, household_id)
    turn = ButlerTurn.objects.filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).select_related("context_message__author__user", "shared_message").first()
    if turn is None:
        raise Http404
    return JsonResponse({"turn": serialize_butler_turn(turn)})


@login_required
@require_POST
def butler_turn_action(request, household_id, turn_id):
    member = membership(request.user, household_id)
    action = request.POST.get("action", "")
    if action == "confirm":
        turn = confirm_butler_turn(member, turn_id)
        if turn is None:
            raise Http404
        if _wants_json(request):
            return JsonResponse({"turn": serialize_butler_turn(turn)})
        return redirect(_chat_url(household_id, butler=True))
    if action == "cancel":
        turn = cancel_butler_turn(member, turn_id)
        if turn is None:
            raise Http404
        if _wants_json(request):
            return JsonResponse({"turn": serialize_butler_turn(turn)})
        return redirect(_chat_url(household_id, butler=True))
    if action == "share":
        try:
            turn, shared = share_butler_turn(member, turn_id)
        except ValueError as exc:
            if _wants_json(request):
                return JsonResponse({"error": str(exc)}, status=400)
            return HttpResponse(str(exc), status=400)
        if turn is None:
            raise Http404
        if _wants_json(request):
            return JsonResponse({
                "turn": serialize_butler_turn(turn),
                "message": serialize_message(shared, household_id, member=member),
            })
        return redirect(_chat_url(household_id))
    return HttpResponse("Ungültige Butler-Aktion", status=400)
