"""Session-authenticated web views for Familienchat and private Butler interaction.

GET endpoints are strictly read-only (no read-state or turn-expiry writes).
Read state advances monotonically via explicit POST after visible rendering.
"""
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .chat import (
    BUTLER_REPLY_AUDIO_TTL, ButlerUnavailableError, butler_availability, cancel_butler_turn,
    confirm_butler_turn, create_butler_turn, mark_read_through, member_butler_turns, post_message,
    recent_messages, remove_chat_photo, reply_audio_available, serialize_butler_turn,
    serialize_message, share_butler_turn, unread_count,
)
from .models import ButlerTurn
from .services import OperationConflict, membership


def _wants_json(request):
    return "application/json" in request.headers.get("Accept", "") or request.headers.get("X-Requested-With") == "fetch"


def _serialize_turn_for_view(turn, household_id, *, availability=None):
    audio_url = reverse("butler_turn_reply_audio", args=[household_id, turn.pk])
    return serialize_butler_turn(turn, availability=availability, reply_audio_url=audio_url)


def _chat_url(household_id, *, butler=False, notice=""):
    url = reverse("dashboard", args=[household_id]) + "?section=chat"
    if butler:
        url += "&butler=1"
    if notice:
        url += "&notice=" + notice
    return url


def chat_section_context(member, request):
    """Pure read-only context for rendering the chat section."""
    messages, more = recent_messages(member)
    turns = member_butler_turns(member)
    avail = butler_availability(member)
    serialized = [serialize_message(row, member.household_id, member=member) for row in messages]
    return {
        "chat_member_id": str(member.pk),
        "chat_messages": serialized,
        "chat_last_message_id": serialized[-1]["id"] if serialized else "",
        "chat_more": more,
        "chat_request_id": str(uuid4()),
        "butler_request_id": str(uuid4()),
        "butler_open": request.GET.get("butler") in ("1", "voice"),
        "butler_voice": request.GET.get("butler") == "voice",
        "butler_availability": avail,
        "butler_turns": [_serialize_turn_for_view(t, member.household_id, availability=avail) for t in turns],
    }


@login_required
@require_POST
def chat_send(request, household_id):
    member = membership(request.user, household_id)
    photo = request.FILES.get("photo")
    request_id = (request.POST.get("request_id") or "").strip() or None
    try:
        message, created = post_message(
            member, request.POST.get("body", ""), photo_upload=photo, request_id=request_id
        )
    except OperationConflict as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=409)
        return HttpResponse(str(exc), status=409)
    except ValueError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(str(exc), status=400)
    if _wants_json(request):
        item = serialize_message(message, household_id, member=member)
        if message.photo_id:
            item["photo_url"] = reverse("document_file", args=[household_id, message.photo_id])
        return JsonResponse({"message": item, "replayed": not created}, status=201 if created else 200)
    return redirect(_chat_url(household_id))


@login_required
@require_POST
def chat_remove_photo(request, household_id, message_id):
    """Remove the author's shared photo from a chat message without violating nonempty constraints."""
    member = membership(request.user, household_id)
    msg = remove_chat_photo(member, message_id)
    if msg is None:
        raise Http404
    if _wants_json(request):
        item = serialize_message(msg, household_id, member=member)
        return JsonResponse({"message": item})
    return redirect(_chat_url(household_id))


@login_required
@require_POST
def chat_mark_read(request, household_id):
    """Monotonically mark chat messages read up to the last displayed message."""
    member = membership(request.user, household_id)
    last_id = (request.POST.get("last_message_id") or "").strip()
    if not last_id:
        return JsonResponse({"error": "last_message_id erforderlich"}, status=400)
    try:
        state = mark_read_through(member, last_id)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    if state is None:
        raise Http404
    if _wants_json(request):
        return JsonResponse({
            "unread_count": unread_count(member),
            "last_read_at": state.last_read_at.isoformat() if state.last_read_at else None,
        })
    return redirect(_chat_url(household_id))


@login_required
@require_GET
def chat_messages_json(request, household_id):
    """Strictly read-only fetch of recent household messages."""
    member = membership(request.user, household_id)
    rows, more = recent_messages(member)
    items = []
    for row in rows:
        item = serialize_message(row, household_id, member=member)
        if row.photo_id:
            item["photo_url"] = reverse("document_file", args=[household_id, row.photo_id])
        items.append(item)
    return JsonResponse({
        "messages": items,
        "more": more,
        "unread_count": unread_count(member),
        "butler_availability": butler_availability(member),
    })


@login_required
@require_GET
def butler_availability_status(request, household_id):
    """Strictly read-only member-scoped Butler liveness snapshot."""
    member = membership(request.user, household_id)
    response = JsonResponse({"butler_availability": butler_availability(member)})
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_POST
def butler_ask(request, household_id):
    member = membership(request.user, household_id)
    audio = request.FILES.get("audio")
    context_id = (request.POST.get("context_message_id") or "").strip() or None
    request_id = (request.POST.get("request_id") or "").strip() or None
    reply_to_id = (request.POST.get("reply_to_turn_id") or "").strip() or None
    allow_external = request.POST.get("allow_external_public") == "yes"
    want_voice_reply = request.POST.get("want_voice_reply") == "yes"
    try:
        turn, created = create_butler_turn(
            member,
            input_text=request.POST.get("input_text", ""),
            audio_upload=audio,
            context_message_id=context_id,
            request_id=request_id,
            allow_external_public=allow_external,
            reply_to_turn_id=reply_to_id,
            want_voice_reply=want_voice_reply,
        )
    except OperationConflict as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=409)
        return HttpResponse(str(exc), status=409)
    except ButlerUnavailableError as exc:
        avail = butler_availability(member)
        if _wants_json(request):
            return JsonResponse({"error": str(exc), "butler_availability": avail}, status=503)
        return HttpResponse(str(exc), status=503)
    except ValueError as exc:
        if _wants_json(request):
            return JsonResponse({"error": str(exc)}, status=400)
        return HttpResponse(str(exc), status=400)
    avail = butler_availability(member)
    if _wants_json(request):
        return JsonResponse({
            "turn": _serialize_turn_for_view(turn, household_id, availability=avail),
            "replayed": not created,
            "butler_availability": avail,
        }, status=201 if created else 200)
    return redirect(_chat_url(household_id, butler=True))


@login_required
@require_GET
def butler_turn_status(request, household_id, turn_id):
    member = membership(request.user, household_id)
    turn = ButlerTurn.objects.filter(
        pk=turn_id, member=member, household_id=member.household_id
    ).select_related("context_message__author__user", "shared_message").defer(
        "audio_data", "reply_audio_data"
    ).first()
    if turn is None:
        raise Http404
    avail = butler_availability(member)
    response = JsonResponse({
        "turn": _serialize_turn_for_view(turn, household_id, availability=avail),
        "butler_availability": avail,
    })
    response["Cache-Control"] = "no-store, private"
    return response


@login_required
@require_GET
def butler_turn_reply_audio(request, household_id, turn_id):
    """Serve private local WAV reply audio strictly to the owning member, never cached or shared."""
    member = membership(request.user, household_id)
    now = timezone.now()
    turn = ButlerTurn.objects.filter(
        pk=turn_id,
        member=member,
        household_id=member.household_id,
        updated_at__gt=now - BUTLER_REPLY_AUDIO_TTL,
    ).only("status", "reply_audio_data", "reply_audio_mime", "created_at", "updated_at").first()
    if turn is None or not turn.reply_audio_data or not reply_audio_available(turn, now=now):
        raise Http404
    response = HttpResponse(bytes(turn.reply_audio_data), content_type="audio/wav")
    response["Cache-Control"] = "no-store, private"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    response["Content-Disposition"] = "inline"
    return response


@login_required
@require_POST
def butler_turn_action(request, household_id, turn_id):
    member = membership(request.user, household_id)
    action = request.POST.get("action", "")
    if action == "confirm":
        try:
            turn = confirm_butler_turn(member, turn_id)
        except ButlerUnavailableError as exc:
            avail = butler_availability(member)
            if _wants_json(request):
                return JsonResponse({"error": str(exc), "butler_availability": avail}, status=503)
            return HttpResponse(str(exc), status=503)
        if turn is None:
            raise Http404
        avail = butler_availability(member)
        if _wants_json(request):
            return JsonResponse({
                "turn": _serialize_turn_for_view(turn, household_id, availability=avail),
                "butler_availability": avail,
            })
        return redirect(_chat_url(household_id, butler=True))
    if action == "cancel":
        turn = cancel_butler_turn(member, turn_id)
        if turn is None:
            raise Http404
        avail = butler_availability(member)
        if _wants_json(request):
            return JsonResponse({
                "turn": _serialize_turn_for_view(turn, household_id, availability=avail),
                "butler_availability": avail,
            })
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
        avail = butler_availability(member)
        if _wants_json(request):
            return JsonResponse({
                "turn": _serialize_turn_for_view(turn, household_id, availability=avail),
                "message": serialize_message(shared, household_id, member=member),
                "butler_availability": avail,
            })
        return redirect(_chat_url(household_id))
    return HttpResponse("Ungültige Butler-Aktion", status=400)
