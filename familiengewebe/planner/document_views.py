"""Invitation import, event documents and safe document display."""
from urllib.parse import quote

from django import forms
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from . import documents as docs
from .forms import EventForm
from .models import Document, Event, EventInfo, Membership
from .services import OperationConflict, create_entry, membership, update_event
from .stale import stale_page


class EventInfoForm(forms.ModelForm):
    class Meta:
        model = EventInfo
        fields = ["location", "program", "description", "organizer", "participants", "reply", "reply_due"]
        labels = {"location": "Ort / Adresse", "program": "Programm", "description": "Beschreibung",
                  "organizer": "Organisation (nur Notiz)",
                  "participants": "Teilnehmer (nur Notiz, keine Benachrichtigung)",
                  "reply": "Rückmeldung", "reply_due": "Rückmeldung bis"}
        help_texts = {"location": "Leer lassen, wenn die Adresse noch unbekannt ist."}
        widgets = {"program": forms.Textarea(attrs={"rows": 4}),
                   "description": forms.Textarea(attrs={"rows": 4}),
                   "reply_due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


def _event_url(household_id, event_id):
    return reverse("event_detail", kwargs={"household_id": household_id, "item_id": event_id})


def _read_uploads(request):
    files = request.FILES.getlist("files")
    if not files or len(files) > docs.MAX_FILES or set(request.FILES.keys()) != {"files"}:
        raise ValueError(f"Eine bis {docs.MAX_FILES} Dateien auswählen.")
    result = []
    for upload in files:
        if upload.size > docs.MAX_DOCUMENT:
            raise ValueError("Jede Datei höchstens 10 MB.")
        result.append((upload.name or "datei", upload.read(docs.MAX_DOCUMENT + 1)))
    return result


def _prefill(texts, ics_items):
    """Initial form values from an attached calendar file or one unambiguous date."""
    initial, hints = {}, {}
    info = {}
    if ics_items:
        first = ics_items[0]
        info = {k: first.pop(k) for k in ("location", "description") if first.get(k)}
        initial.update({k: v for k, v in first.items() if v not in (None, "")})
    joined = "\n".join(texts)
    found = docs.suggestions(joined)
    hints = {"dates": found["dates"], "times": found["times"], "reply_due": found["reply_due"]}
    hints["info"] = info
    if "start" not in initial and found["start"]:
        initial["start"] = found["start"]
    if found["start_time"] and initial.get("start") and not initial.get("start_time"):
        initial["start_time"] = found["start_time"]
    return initial, hints


def _store_uploads(member, uploads):
    """Store every upload first, so the original exists before any event does.

    Texts and calendar previews carry the pk of their source upload (the mail
    original for mail parts), so known mails can be left out of a preview.
    """
    stored, texts, ics_items, mails = [], [], [], []
    for name, data in uploads:
        kind, _ = docs.sniff(data, name)
        if kind == "eml":
            original, parts, mail = docs.store_mail(member, data, name)
            mails.append((original, parts, mail))
            stored += [original, *parts]
            texts.append((original.pk, mail["subject"] + "\n" + mail["text"]))
            for part in parts:
                if part.kind == "ics":
                    ics_items += [(original.pk, item) for item in _calendar_items(bytes(part.data))]
            continue
        document, _ = docs.store(member, data, name)
        stored.append(document)
        if kind == "text":
            texts.append((document.pk, data[:docs.MAX_TEXT].decode("utf-8", "replace")))
        elif kind == "ics":
            ics_items += [(document.pk, item) for item in _calendar_items(data)]
    return stored, texts, ics_items, mails


def _calendar_items(data):
    preview = docs.calendar_preview(data)
    return [preview] if preview else []


def _existing_import(request, member, mails, stored):
    """Known mails: attach to their event. Returns (event, status, still unassigned documents).

    The whole batch joins a known event only when every mail in it belongs to that
    same event; unrelated new mails keep their own preview instead.
    """
    targets = {}
    for original, parts, mail in mails:
        event, status = docs.resolve_mail(member, original, mail)
        targets[original.pk] = (event, status, [original, *parts])
    found = {t[0].pk for t in targets.values() if t[0] is not None}
    if mails and len(found) == 1 and all(t[0] is not None for t in targets.values()):
        event, status, _ = next(iter(targets.values()))
        docs.attach_mail(member, event, stored[0], stored[1:])
        return event, status, []
    unassigned, in_mail = [], set()
    for event, _, documents in targets.values():
        in_mail |= {d.pk for d in documents}
        if event is not None:
            docs.attach_mail(member, event, documents[0], documents[1:])
        else:
            unassigned += documents
    # A part reused by a known and a new mail stays with the new mail as well.
    unassigned += [d for d in stored if d.pk not in in_mail]
    return None, "", list({d.pk: d for d in unassigned}.values())


def _initial_title(mails, initial):
    if not initial.get("title") and mails:
        subject = mails[0][2]["subject"]
        for prefix in ("AW:", "WG:", "Fwd:", "FW:", "Re:"):
            if subject.lower().startswith(prefix.lower()):
                subject = subject[len(prefix):].strip()
        initial["title"] = subject
    return initial


@login_required
@require_http_methods(["GET", "POST"])
def invitation_import(request, household_id):
    member = membership(request.user, household_id)
    context = {"household": member.household, "section": "settings"}
    if request.method == "GET":
        return render(request, "planner/invitation_import.html", context)
    if request.POST.get("action") == "confirm":
        return _confirm(request, member, context)
    try:
        uploads = _read_uploads(request)
        with transaction.atomic():
            stored, texts, ics_items, mails = _store_uploads(member, uploads)
            event, status, stored = _existing_import(request, member, mails, stored)
            mails = [m for m in mails if m[0] in stored]
            # Known mails must not leak their title, dates or place into a new preview.
            keep = {d.pk for d in stored}
            texts = [text for source, text in texts if source in keep]
            ics_items = [item for source, item in ics_items if source in keep]
    except ValueError as error:
        context["error"] = str(error)
        return render(request, "planner/invitation_import.html", context, status=400)
    if event is not None:
        return redirect(_event_url(household_id, event.pk) + f"?import={status}")
    initial, hints = _prefill(texts, ics_items)
    initial = _initial_title(mails, initial)
    initial.setdefault("visibility", "shared")
    context.update(stored=stored, hints=hints, mails=[m for _, _, m in mails],
                   shared_ids=set(),
                   form=EventForm(initial=initial, inclusive_dates=True, appearance_member=member),
                   info_form=EventInfoForm(initial={**hints["info"], **({"reply": "open", "reply_due": hints["reply_due"]}
                                           if mails or hints["reply_due"] else {})}),
                   texts=texts)
    return render(request, "planner/invitation_import.html", context)


class MixedImport(Exception):
    """A confirmed batch now spans an imported and a new invitation."""


def _confirm(request, member, context):
    ids = request.POST.getlist("document")
    stored = list(Document.objects.filter(owner=member, pk__in=ids[:(docs.MAX_PARTS + 1) * docs.MAX_FILES]))
    if not stored or len(stored) != len(set(ids)):
        context["error"] = "Die Unterlagen fehlen. Bitte die Einladung erneut auswählen; nichts wurde angelegt."
        return render(request, "planner/invitation_import.html", context, status=400)
    data = request.POST
    form = EventForm(data, inclusive_dates=True, appearance_member=member)
    info_form = EventInfoForm(data)
    if not (form.is_valid() and info_form.is_valid()):
        # Keep the user's sharing choice; defaults apply only to the first preview.
        context.update(stored=stored, form=form, info_form=info_form, hints={},
                       shared_ids=set(request.POST.getlist("share")))
        return render(request, "planner/invitation_import.html", context, status=400)
    try:
        with transaction.atomic():
            # Serialize this member's confirmations; two previews of one mail yield one event.
            Membership.objects.select_for_update(no_key=True).filter(pk=member.pk).first()
            # Another tab may have imported a mail meanwhile. Only a batch that
            # belongs entirely to one known event joins it; a mixed batch is
            # never merged into the first mail's event.
            targets = [docs.resolve_mail(member, d)[0]
                       for d in stored if d.kind == "eml"]
            known = {t.pk: t for t in targets if t is not None}
            if known:
                if len(known) != 1 or None in targets:
                    raise MixedImport
                target = next(iter(known.values()))
                for item in stored:
                    docs.link(item, event=target)
                return redirect(_event_url(member.household_id, target.pk) + "?import=known")
            event_id = create_entry(member, form)
            event = Event.objects.get(pk=event_id, owner=member)
            info = info_form.save(commit=False)
            info.event = event
            if not EventInfo.objects.filter(event=event).exists():
                info.save()
            for document in stored:
                docs.link(document, event=event)
            # Share only what was selected for the family; never the mail itself.
            if event.visibility == "shared":
                chosen = set(request.POST.getlist("share"))
                for document in stored:
                    if str(document.pk) in chosen and document.kind != "eml":
                        docs.set_visibility(member, document.pk, "shared")
    except OperationConflict:
        context["error"] = "Diese Übernahme wurde bereits mit anderen Angaben ausgeführt. Nichts wurde geändert."
        return render(request, "planner/invitation_import.html", context, status=409)
    except docs.AmbiguousInvitation as error:
        context["error"] = str(error)
        return render(request, "planner/invitation_import.html", context, status=409)
    except MixedImport:
        context["error"] = ("Ein Teil dieser Mails wurde inzwischen übernommen. Bitte die Einladung erneut "
                            "auswählen; nichts wurde angelegt.")
        return render(request, "planner/invitation_import.html", context, status=409)
    return redirect(_event_url(member.household_id, event_id) + "?import=created")


def event_context(member, event):
    """Details and documents for the event page."""
    info = EventInfo.objects.filter(event=event).first()
    visible = list(docs.event_documents(member, event))
    return {"info": info, "documents": visible,
            "info_form": EventInfoForm(instance=info) if event.owner_id == member.pk else None}


@login_required
@require_POST
@transaction.atomic
def event_info(request, household_id, item_id):
    member = membership(request.user, household_id)
    event = get_object_or_404(Event, pk=item_id, owner=member, removed=False)
    if request.POST.get("revision") != str(event.revision):
        return stale_page(request, member, reverse("event_detail", args=[household_id, item_id]))
    info = EventInfo.objects.filter(event=event).first() or EventInfo(event=event)
    form = EventInfoForm(request.POST, instance=info)
    if not form.is_valid():
        return HttpResponseBadRequest("Ungültige Angaben")
    if form.has_changed():
        # Use the same revision and lock as the appointment form. No second clock.
        if not update_event(member, event.pk, event.revision, {}):
            return stale_page(request, member, reverse("event_detail", args=[household_id, item_id]))
        form.save()
        if {"reply", "reply_due"}.intersection(form.changed_data):
            from django.utils import timezone
            Event.objects.filter(pk=event.pk).update(reminder_since=timezone.now())
    return redirect(_event_url(household_id, item_id))


@login_required
@require_POST
def event_documents_upload(request, household_id, item_id):
    member = membership(request.user, household_id)
    event = get_object_or_404(Event, pk=item_id, owner=member, removed=False)
    try:
        uploads = _read_uploads(request)
        with transaction.atomic():
            stored, _, _, _ = _store_uploads(member, uploads)
            for document in stored:
                docs.link(document, event=event)
    except ValueError as error:
        return HttpResponseBadRequest(str(error))
    return redirect(_event_url(household_id, item_id))


@login_required
@require_POST
def document_action(request, household_id, document_id):
    member = membership(request.user, household_id)
    action = request.POST.get("action")
    back = request.POST.get("event")
    event = None
    if back:
        event = get_object_or_404(Event, pk=back, owner=member)
    if action in ("share", "unshare"):
        changed = docs.set_visibility(member, document_id, "shared" if action == "share" else "private")
    elif action == "unlink" and event is not None:
        changed = docs.unlink(member, document_id, event=event)
    elif action == "delete" and request.POST.get("confirm") == "yes":
        changed = docs.delete_document(member, document_id)
    else:
        return HttpResponseBadRequest("Ungültige Aktion")
    if not changed:
        raise Http404
    if event is not None:
        return redirect(_event_url(household_id, event.pk))
    return redirect(reverse("documents", kwargs={"household_id": household_id}))


@login_required
def document_list(request, household_id):
    member = membership(request.user, household_id)
    rows = (Document.objects.filter(owner=member, source__isnull=True).defer("data")
            .annotate(part_count=Count("parts", distinct=True))
            .prefetch_related("links__event").order_by("-created_at")[:200])
    return render(request, "planner/documents.html", {"household": member.household, "section": "settings", "rows": rows})


def _visible_document(member, document_id):
    return get_object_or_404(docs.visible_documents(member), pk=document_id)


@login_required
def document_detail(request, household_id, document_id):
    member = membership(request.user, household_id)
    document = _visible_document(member, document_id)
    context = {"household": member.household, "document": document,
               "own": document.owner_id == member.pk,
               "events": [link.event for link in document.links.select_related("event")
                          if link.event and docs.can_view_event(member, link.event)]}
    if document.kind == "eml":
        mail = docs.parse_mail(bytes(document.data))
        context["mail"] = mail
        if context["own"] and mail["references"] and len(context["events"]) == 1:
            event = context["events"][0]
            if event.owner_id == member.pk and not event.removed:
                context["comparison"] = docs.mail_comparison(event, mail)
        context["parts"] = docs.visible_documents(member).filter(source=document)
        if context["own"] and mail["message_id"]:
            context["gmail"] = ("https://mail.google.com/mail/u/0/#search/rfc822msgid:" +
                                quote(mail["message_id"].strip("<>"), safe=""))
    elif document.kind == "text":
        context["text"] = bytes(document.data[:docs.MAX_TEXT]).decode("utf-8", "replace")
    context["inline_image"] = document.kind == "image" and docs.sniff(bytes(document.data[:16]))[1] in docs.INLINE_IMAGES
    return render(request, "planner/document.html", context)


@login_required
def document_file(request, household_id, document_id):
    member = membership(request.user, household_id)
    document = _visible_document(member, document_id)
    data = bytes(document.data)
    _, subtype = docs.sniff(data[:16])
    inline = document.kind == "image" and subtype in docs.INLINE_IMAGES
    content_type = {"pdf": "application/pdf", "eml": "message/rfc822", "ics": "text/calendar"}.get(
        document.kind, docs.INLINE_IMAGES.get(subtype, "application/octet-stream"))
    response = HttpResponse(data, content_type=content_type)
    disposition = "inline" if inline else "attachment"
    response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(document.filename)}"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response
