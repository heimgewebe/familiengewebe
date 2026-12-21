"""Invitation import and documents, with synthetic messages only."""
import re
from email.message import EmailMessage
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import Document, DocumentLink, Event, EventInfo, Household, Membership
from .tests import PlannerClient

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def invitation(message_id="<inv-1@example.invalid>", *, card=PNG, html=False, extra=None):
    mail = EmailMessage()
    mail["From"] = "Absender <sender@example.invalid>"
    mail["To"] = "empfaenger@example.invalid"
    mail["Subject"] = "Einladung: Testfeier"
    mail["Date"] = "Mon, 01 Mar 2027 10:00:00 +0100"
    mail["Message-ID"] = message_id
    body = "Wir feiern am 12. Juni 2027 um 14:30 Uhr im Testsaal.\nBitte bis 1. Mai 2027 antworten."
    if html:
        mail.set_content("<p>Hallo<script>alert(1)</script><img src='https://example.invalid/x.png'>"
                         "</p><p>Am 12.06.2027</p>", subtype="html")
    else:
        mail.set_content(body)
    if card:
        mail.add_attachment(card, maintype="image", subtype="png", filename="karte.png")
    if extra:
        mail.add_attachment(extra, maintype="application", subtype="pdf", filename="programm.pdf")
    return mail.as_bytes()


def reply(to="<inv-1@example.invalid>"):
    mail = EmailMessage()
    mail["From"] = "empfaenger@example.invalid"
    mail["To"] = "sender@example.invalid"
    mail["Subject"] = "AW: Einladung: Testfeier"
    mail["Message-ID"] = "<reply-1@example.invalid>"
    mail["In-Reply-To"] = to
    mail["References"] = to
    mail.set_content("Wir kommen gern.")
    return mail.as_bytes()


class InvitationTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        User = get_user_model()
        self.a, self.b, self.c = [User.objects.create_user(username=n) for n in ("a", "b", "c")]
        self.h = Household.objects.create(name="Test")
        other = Household.objects.create(name="Other")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.mc = Membership.objects.create(user=self.c, household=other)
        self.url = reverse("invitation_import", args=[self.h.pk])
        self.client.force_login(self.a)

    def upload(self, *files, url=None):
        uploads = [SimpleUploadedFile(name, data) for name, data in files]
        return self.client.post(url or self.url, {"files": uploads})

    def confirm(self, page, **changes):
        ids = re.findall(r'name="document" value="([0-9a-f-]{36})"', page.content.decode())
        changes.setdefault("share", re.findall(r'name="share" value="([0-9a-f-]{36})" checked', page.content.decode()))
        operation = re.search(r'name="operation_id" value="([0-9a-f-]{36})"', page.content.decode()).group(1)
        data = {"action": "confirm", "document": ids, "operation_id": operation, "title": "Testfeier",
                "visibility": "shared", "start": "2027-06-12", "end": "", "start_time": "14:30",
                "end_time": "", "zone": "Europe/Berlin", "frequency": "none", "repeat_count": 1,
                "date_semantics": "inclusive", "location": "Testsaal", "program": "14:30 Empfang",
                "reply": "open", "reply_due": "2027-05-01", "open_end": "on", **changes}
        return self.client.post(self.url, data)

    def test_mail_import_creates_exactly_one_event_with_private_originals(self):
        page = self.upload(("einladung.eml", invitation()))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Einladung: Testfeier")
        self.assertContains(page, 'value="2027-06-12"')
        self.assertContains(page, 'value="14:30"')
        self.assertContains(page, 'name="reply_due" value="2027-05-01"')
        self.assertEqual(Document.objects.filter(owner=self.ma).count(), 2)
        self.assertFalse(Document.objects.filter(visibility="shared").exists())
        self.assertEqual(Event.objects.count(), 0)
        done = self.confirm(page)
        self.assertEqual(done.status_code, 302)
        self.assertIn("import=created", done["Location"])
        # A repeated confirmation (double tap, lost response) creates nothing new.
        self.assertEqual(self.confirm(page).status_code, 302)
        event = Event.objects.get()
        self.assertEqual(event.info.location, "Testsaal")
        self.assertTrue(event.open_end)
        self.assertEqual(DocumentLink.objects.filter(event=event).count(), 2)
        detail = self.client.get(done["Location"])
        self.assertContains(detail, "Testsaal")
        self.assertContains(detail, "karte.png")

    def test_reimport_and_missing_attachment_reuse_the_event(self):
        page = self.upload(("einladung.eml", invitation(card=None)))
        self.confirm(page)
        event = Event.objects.get()
        again = self.upload(("einladung.eml", invitation(card=None)))
        self.assertRedirects(again, reverse("event_detail", args=[self.h.pk, event.pk]) + "?import=known",
                             fetch_redirect_response=False)
        # Same message, now with the card that was missing before: no second event.
        fuller = self.upload(("nochmal.eml", invitation(card=PNG)))
        self.assertIn("import=known", fuller["Location"])
        self.assertEqual(Event.objects.count(), 1)
        self.assertTrue(DocumentLink.objects.filter(event=event, document__filename="karte.png").exists())

    def test_same_card_alone_is_not_the_same_invitation(self):
        self.confirm(self.upload(("einladung.eml", invitation())))
        page = self.upload(("andere.eml", invitation("<inv-2@example.invalid>")))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Termin prüfen")

    def test_followup_mail_is_linked_without_changing_the_reply_status(self):
        self.confirm(self.upload(("einladung.eml", invitation())))
        event = Event.objects.get()
        answered = self.upload(("antwort.eml", reply()))
        self.assertIn("import=followup", answered["Location"])
        self.assertEqual(EventInfo.objects.get(event=event).reply, "open")
        self.assertTrue(DocumentLink.objects.filter(event=event, document__filename="antwort.eml").exists())
        self.assertEqual(Event.objects.count(), 1)

    def test_private_followup_review_preserves_shared_event(self):
        self.confirm(self.upload(("original.eml", invitation())))
        event = Event.objects.get()
        raw = reply().replace(b"Wir kommen gern.", b"Absage? Neuer Vorschlag 13.06.2027, 16 Uhr. Bitte bis 02.05.2027.")
        self.upload(("update.eml", raw))
        doc = Document.objects.get(filename="update.eml")
        url = reverse("document_detail", args=[self.h.pk, doc.pk])
        page = self.client.get(url)
        self.assertContains(page, "Mögliche Absage")
        self.assertContains(page, "Im Termin: 14:30")
        self.assertContains(page, "In der Mail: 16:00")
        self.assertContains(page, "In der Mail: 2027-05-02")
        self.assertContains(page, "In der Mail: 2027-06-13")
        event.refresh_from_db()
        self.assertEqual((event.removed, event.revision, event.info.reply), (False, 1, "open"))
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(reverse("event_detail", args=[self.h.pk, event.pk])), "Mögliche Absage")

    def test_conflicting_threads_at_upload_and_confirmation(self):
        message = reply("<inv-1@example.invalid> <second@example.invalid>")
        page = self.upload(("antwort.eml", message))
        self.confirm(self.upload(("a.eml", invitation())))
        self.confirm(self.upload(("b.eml", invitation("<second@example.invalid>"))))
        before = DocumentLink.objects.count()
        self.assertContains(self.confirm(page), "mehrere Termine", status_code=409)
        self.assertContains(self.upload(("antwort.eml", message)), "mehrere Termine", status_code=400)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(DocumentLink.objects.count(), before)

    def test_two_previews_of_one_mail_create_one_event(self):
        first = self.upload(("einladung.eml", invitation()))
        second = self.upload(("einladung.eml", invitation()))
        self.confirm(first)
        again = self.confirm(second)
        self.assertIn("import=known", again["Location"])
        self.assertEqual(Event.objects.count(), 1)

    def test_invitation_calendar_with_location_prefills_details(self):
        ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
               b"UID:y@example.invalid\r\nDTSTAMP:20270101T000000Z\r\nSUMMARY:Feier\r\n"
               b"DTSTART:20270612T123000Z\r\nDTEND:20270612T160000Z\r\nLOCATION:Testsaal\r\n"
               b"ORGANIZER:mailto:sender@example.invalid\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        page = self.upload(("invite.ics", ics))
        self.assertContains(page, 'name="start_time" value="14:30"')
        self.assertContains(page, 'name="location" value="Testsaal"')

    def test_original_mail_cannot_be_shared_even_by_direct_post(self):
        self.confirm(self.upload(("einladung.eml", invitation())))
        event = Event.objects.get()
        mail = Document.objects.get(kind="eml")
        detail = reverse("event_detail", args=[self.h.pk, event.pk])
        action = reverse("document_action", args=[self.h.pk, mail.pk])
        self.assertContains(self.client.get(detail), "Originalmail bleibt privat")
        self.assertEqual(self.client.post(action, {"action": "share", "event": event.pk}).status_code, 404)
        mail.refresh_from_db()
        self.assertEqual(mail.visibility, "private")
        Document.objects.filter(pk=mail.pk).update(visibility="shared")  # legacy data
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(reverse("document_file", args=[self.h.pk, mail.pk])).status_code, 404)
        self.assertNotContains(self.client.get(detail), "einladung.eml")
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(action, {"action": "unshare", "event": event.pk}).status_code, 302)

    def test_open_reply_in_existing_briefings_only_as_count(self):
        from datetime import date
        from .briefing import build_briefing
        from .services import reply_deadlines
        self.confirm(self.upload(("einladung.eml", invitation())), visibility="private")
        day = date(2027, 5, 1)
        def morning(member):
            return build_briefing(member, "morning", today=day)["body"]
        self.assertIn("Offene Rückmeldungen bis 01.05.: 1", morning(self.ma))
        self.assertNotIn("Testfeier", morning(self.ma))
        self.assertNotIn("Davon bereits überfällig", morning(self.ma))
        self.assertNotIn("Davon bereits überfällig",
                         build_briefing(self.ma, "evening", today=day)["body"])
        day = date(2027, 5, 2)
        for period in ("morning", "evening"):
            body = build_briefing(self.ma, period, today=day)["body"]
            self.assertIn("Davon bereits überfällig: 1.", body)
            self.assertNotIn("Testfeier", body)
        self.assertNotIn("Rückmeldungen", build_briefing(
            self.ma, "morning", today=date(2027, 6, 13))["body"])
        self.assertIn("Rückmeldungen", build_briefing(self.ma, "evening", today=date(2027, 4, 30))["body"])
        self.assertNotIn("Rückmeldungen", morning(self.mb))
        self.assertNotIn("Rückmeldungen", morning(self.mc))
        self.assertEqual(len(list(reply_deadlines(self.ma, date(2027, 5, 2), overdue=True))), 1)
        self.assertEqual(list(reply_deadlines(self.ma, date(2027, 6, 13), overdue=True)), [])
        for status in ("yes", "no", "replied", "maybe", ""):
            EventInfo.objects.update(reply=status)
            self.assertNotIn("Rückmeldungen", morning(self.ma))
        EventInfo.objects.update(reply="open")
        Event.objects.update(cancelled_dates=["2027-06-12"])
        self.assertNotIn("Rückmeldungen", morning(self.ma))

    def test_sharing_only_the_card_and_revoking(self):
        self.confirm(self.upload(("einladung.eml", invitation())), share=[])
        event = Event.objects.get()
        original = Document.objects.get(kind="eml")
        card = Document.objects.get(kind="image")
        detail = reverse("event_detail", args=[self.h.pk, event.pk])
        card_file = reverse("document_file", args=[self.h.pk, card.pk])
        mail_page = reverse("document_detail", args=[self.h.pk, original.pk])
        self.client.force_login(self.b)
        page = self.client.get(detail)
        self.assertContains(page, "Testsaal")
        self.assertNotContains(page, "einladung.eml")
        self.assertEqual(self.client.get(card_file).status_code, 404)
        self.client.force_login(self.a)
        action = reverse("document_action", args=[self.h.pk, card.pk])
        self.assertEqual(self.client.post(action, {"action": "share", "event": event.pk}).status_code, 302)
        self.client.force_login(self.b)
        self.assertContains(self.client.get(detail), "karte.png")
        self.assertEqual(self.client.get(card_file).status_code, 200)
        self.assertEqual(self.client.get(mail_page).status_code, 404)
        self.client.force_login(self.c)
        self.assertEqual(self.client.get(card_file).status_code, 404)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.client.force_login(self.a)
        self.client.post(action, {"action": "unshare", "event": event.pk})
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(card_file).status_code, 404)
        # Only the owner may change sharing.
        self.assertEqual(self.client.post(action, {"action": "share", "event": event.pk}).status_code, 404)

    def test_private_event_and_documents_stay_private(self):
        self.confirm(self.upload(("einladung.eml", invitation())), visibility="private")
        event = Event.objects.get()
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(reverse("event_detail", args=[self.h.pk, event.pk])).status_code, 404)

    def test_safe_rendering_and_file_headers(self):
        self.upload(("einladung.eml", invitation(html=True)))
        original = Document.objects.get(kind="eml")
        page = self.client.get(reverse("document_detail", args=[self.h.pk, original.pk]))
        self.assertNotContains(page, "<script>alert")
        self.assertNotContains(page, "https://example.invalid/x.png")
        self.assertContains(page, "Hallo")
        self.assertContains(page, "rfc822msgid:inv-1%40example.invalid")
        raw = self.client.get(reverse("document_file", args=[self.h.pk, original.pk]))
        self.assertTrue(raw["Content-Disposition"].startswith("attachment"))
        self.assertEqual(raw["Content-Security-Policy"], "sandbox; default-src 'none'")
        card = Document.objects.get(kind="image")
        image = self.client.get(reverse("document_file", args=[self.h.pk, card.pk]))
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertTrue(image["Content-Disposition"].startswith("inline"))

    def test_missing_originals_never_report_success(self):
        page = self.confirm(self.upload(("einladung.eml", invitation())), document=[str(uuid4())])
        self.assertEqual(page.status_code, 400)
        self.assertEqual(Event.objects.count(), 0)

    def test_oversized_request_rejected_before_parsing(self):
        response = self.client.post(self.url, b"x", content_type="application/octet-stream",
                                    CONTENT_LENGTH=str(27 * 1024 * 1024))
        self.assertEqual(response.status_code, 413)

    def test_delete_document_removes_parts(self):
        self.upload(("einladung.eml", invitation()))
        original = Document.objects.get(kind="eml")
        action = reverse("document_action", args=[self.h.pk, original.pk])
        self.assertEqual(self.client.post(action, {"action": "delete", "confirm": "yes"}).status_code, 302)
        self.assertEqual(Document.objects.count(), 0)

    def test_owner_adds_file_and_details_on_event_page(self):
        self.client.post(reverse("add", args=[self.h.pk, "event"]), {
            "title": "Arzt", "visibility": "private", "start": "2027-01-02", "end": "2027-01-03",
            "operation_id": str(uuid4())})
        event = Event.objects.get()
        self.upload(("befund.pdf", b"%PDF-1.4 synthetic"),
                    url=reverse("event_documents_upload", args=[self.h.pk, event.pk]))
        self.assertTrue(DocumentLink.objects.filter(event=event, document__kind="pdf").exists())
        url = reverse("event_info", args=[self.h.pk, event.pk])
        self.assertEqual(self.client.post(url, {"location": "Praxis", "revision": event.revision}).status_code, 302)
        for data in ({"location": "Veraltet", "revision": event.revision}, {"location": "Ohne Version"}):
            self.assertEqual(self.client.post(url, data).status_code, 409)
        self.assertEqual(EventInfo.objects.get(event=event).location, "Praxis")

    def test_multiple_files_in_one_selection(self):
        page = self.upload(("einladung.eml", invitation(card=None)), ("karte.png", PNG))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(Document.objects.count(), 2)

    def test_open_end_without_end_time(self):
        done = self.confirm(self.upload(("einladung.eml", invitation())), end_time="")
        self.assertEqual(done.status_code, 302)
        event = Event.objects.get()
        self.assertTrue(event.open_end)
        self.assertEqual(event.end, event.start)
        # No invented end anywhere: export has no DTEND, snapshot shows a point in time.
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-06-01&days=31")
        self.assertIn(b"DTSTART", export.content)
        self.assertNotIn(b"DTEND", export.content)
        snap = self.client.get(reverse("snapshot", args=[self.h.pk]) + "?from=2027-06-12").json()
        item = snap["events"]["items"][0]
        self.assertEqual(item["start_at"], item["end_at"])
        page = self.client.get(reverse("dashboard", args=[self.h.pk]) + "?section=calendar&view=day&from=2027-06-12")
        self.assertContains(page, "ab 14:30")

    def test_calendar_attachment_prefills_times(self):
        ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\nBEGIN:VEVENT\r\nUID:x@example.invalid\r\n"
               b"DTSTAMP:20270101T000000Z\r\nSUMMARY:Feier\r\nDTSTART;TZID=Europe/Berlin:20270612T143000\r\n"
               b"DTEND;TZID=Europe/Berlin:20270612T180000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        page = self.upload(("termin.ics", ics))
        self.assertContains(page, 'name="start_time" value="14:30"')
        self.assertContains(page, 'name="end_time" value="18:00"')

    def test_deleting_one_mail_keeps_a_card_reused_by_another_event(self):
        self.confirm(self.upload(("eins.eml", invitation())))
        self.confirm(self.upload(("zwei.eml", invitation("<inv-2@example.invalid>"))), title="Zweite Feier")
        first = Document.objects.get(filename="eins.eml")
        second_event = Event.objects.get(title="Zweite Feier")
        action = reverse("document_action", args=[self.h.pk, first.pk])
        self.client.post(action, {"action": "delete", "confirm": "yes"})
        self.assertTrue(DocumentLink.objects.filter(event=second_event, document__filename="karte.png").exists())
        self.assertFalse(Document.objects.filter(pk=first.pk).exists())

    def test_known_mail_with_extra_file_links_everything(self):
        self.confirm(self.upload(("einladung.eml", invitation(card=None))))
        event = Event.objects.get()
        again = self.upload(("einladung.eml", invitation(card=None)), ("programm.pdf", b"%PDF-1.4 x"))
        self.assertIn("import=known", again["Location"])
        self.assertTrue(DocumentLink.objects.filter(event=event, document__kind="pdf").exists())

    def test_nested_calendar_wins_over_text_time(self):
        from email.message import EmailMessage
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = "a@example.invalid", "b@example.invalid", "Feier"
        mail["Message-ID"] = "<cal-1@example.invalid>"
        mail.set_content("Einlass ab 13 Uhr")
        ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
               "UID:z@example.invalid\r\nDTSTAMP:20270101T000000Z\r\nSUMMARY:Feier\r\n"
               "DTSTART:20270612T123000Z\r\nDTEND:20270612T160000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
        mail.add_alternative(ics, subtype="calendar")
        page = self.upload(("feier.eml", mail.as_bytes()))
        self.assertContains(page, 'name="start_time" value="14:30"')

    def test_batch_with_known_and_new_mail_keeps_new_one_separate(self):
        self.confirm(self.upload(("a.eml", invitation(card=None))))
        known = Event.objects.get()
        page = self.upload(("a.eml", invitation(card=None)), ("b.eml", invitation("<inv-9@example.invalid>", card=None)))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, ">a.eml<")
        self.assertContains(page, ">b.eml<")
        self.assertFalse(DocumentLink.objects.filter(event=known, document__filename="b.eml").exists())

    def test_confirm_of_mixed_batch_never_joins_the_first_known_event(self):
        page = self.upload(("a.eml", invitation(card=None)), ("b.eml", invitation("<inv-9@example.invalid>", card=None)))
        # Another tab imports only a.eml before this preview is confirmed.
        self.confirm(self.upload(("a.eml", invitation(card=None))))
        known = Event.objects.get()
        done = self.confirm(page)
        self.assertEqual(done.status_code, 409)
        self.assertEqual(Event.objects.count(), 1)
        self.assertFalse(DocumentLink.objects.filter(event=known, document__filename="b.eml").exists())

    def test_document_list_and_shared_series_view(self):
        self.upload(("einladung.eml", invitation()))
        page = self.client.get(reverse("documents", args=[self.h.pk]))
        self.assertContains(page, "1 Anhänge")
        self.client.post(reverse("add", args=[self.h.pk, "event"]), {
            "title": "Training", "visibility": "shared", "start": "2027-01-04", "end": "2027-01-05",
            "frequency": "weekly", "repeat_count": 3, "operation_id": str(uuid4())})
        series = Event.objects.get(title="Training")
        self.client.force_login(self.b)
        view = self.client.get(reverse("event_detail", args=[self.h.pk, series.pk]))
        self.assertContains(view, "Termine der Serie")
        self.assertContains(view, "18. Januar 2027")

    def test_card_shared_on_import_mail_stays_private(self):
        page = self.upload(("einladung.eml", invitation()))
        self.assertNotRegex(page.content.decode(), r'name="share" value="[0-9a-f-]{36}" checked')
        self.confirm(page, share=[str(Document.objects.get(kind="image").pk)])
        self.assertEqual(Document.objects.get(kind="image").visibility, "shared")
        self.assertEqual(Document.objects.get(kind="eml").visibility, "private")
        event = Event.objects.get()
        self.client.force_login(self.b)
        page = self.client.get(reverse("event_detail", args=[self.h.pk, event.pk]))
        self.assertContains(page, "karte.png")
        self.assertContains(page, "Testsaal")
        self.assertNotContains(page, "einladung.eml")

    def test_known_mail_does_not_prefill_a_new_preview(self):
        ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\nBEGIN:VEVENT\r\nUID:k@example.invalid\r\n"
               b"DTSTAMP:20270101T000000Z\r\nSUMMARY:Alte Feier\r\nLOCATION:Alter Ort\r\n"
               b"DTSTART;TZID=Europe/Berlin:20270301T090000\r\nDTEND;TZID=Europe/Berlin:20270301T100000\r\n"
               b"END:VEVENT\r\nEND:VCALENDAR\r\n")
        mail = EmailMessage()
        mail["From"], mail["To"], mail["Subject"] = "a@example.invalid", "b@example.invalid", "Alte Feier"
        mail["Message-ID"] = "<old@example.invalid>"
        mail.set_content("Termin anbei")
        mail.add_attachment(ics, maintype="text", subtype="calendar", filename="alt.ics")
        old = mail.as_bytes()
        self.confirm(self.upload(("alt.eml", old)), title="Alte Feier")
        page = self.upload(("alt.eml", old), ("neu.eml", invitation("<new@example.invalid>", card=None)))
        self.assertNotContains(page, "Alter Ort")
        self.assertNotContains(page, 'value="09:00"')
        self.assertContains(page, 'name="start_time" value="14:30"')

    def test_shared_view_shows_full_duration_and_open_end(self):
        self.client.post(reverse("add", args=[self.h.pk, "event"]), {
            "title": "Wochenende", "visibility": "shared", "start": "2027-07-02", "end": "2027-07-04",
            "date_semantics": "inclusive", "frequency": "none", "repeat_count": 1, "operation_id": str(uuid4())})
        self.confirm(self.upload(("einladung.eml", invitation())))
        weekend, party = Event.objects.get(title="Wochenende"), Event.objects.get(title="Testfeier")
        self.client.force_login(self.b)
        view = self.client.get(reverse("event_detail", args=[self.h.pk, weekend.pk]))
        self.assertContains(view, "4. Juli 2027")
        view = self.client.get(reverse("event_detail", args=[self.h.pk, party.pk]))
        self.assertContains(view, "ab 14:30 (Ende offen)")

    def test_open_end_survives_occurrence_edit(self):
        from .services import occurrence_form, occurrence_form_changes
        from .calendar_core import expand
        self.client.post(reverse("add", args=[self.h.pk, "event"]), {
            "title": "Stammtisch", "visibility": "shared", "start": "2027-01-04", "end": "2027-01-04",
            "start_time": "19:00", "open_end": "on", "zone": "Europe/Berlin", "date_semantics": "inclusive",
            "frequency": "weekly", "repeat_count": 3, "operation_id": str(uuid4())})
        series = Event.objects.get(title="Stammtisch")
        self.assertTrue(series.open_end)
        form = occurrence_form(series, "2027-01-11", {"title": "Stammtisch spezial", "visibility": "shared",
                               "start": "2027-01-11", "end": "2027-01-11", "start_time": "20:00", "end_time": "",
                               "open_end": "on", "zone": "Europe/Berlin", "frequency": "none", "repeat_count": 1,
                               "date_semantics": "inclusive"}, inclusive_dates=True)
        self.assertTrue(form.is_valid(), form.errors)
        series.occurrence_overrides = occurrence_form_changes(series, "2027-01-11", form)["occurrence_overrides"]
        moved = [o for o in expand(series) if o.occurrence_date == "2027-01-11"][0]
        self.assertTrue(moved.open_end)
        self.assertEqual(occurrence_form(series, "2027-01-18").initial.get("end_time"), None)

    def test_confirm_accepts_every_original_of_a_full_batch(self):
        from unittest.mock import patch
        from . import documents
        with patch.object(documents, "MAX_PARTS", 1), patch.object(documents, "MAX_FILES", 2):
            page = self.upload(("a.eml", invitation("<a@example.invalid>", card=PNG + b"a")),
                               ("b.eml", invitation("<b@example.invalid>", card=PNG + b"b")))
            self.assertEqual(self.confirm(page).status_code, 302)
        self.assertEqual(DocumentLink.objects.filter(event=Event.objects.get()).count(), 4)

    def test_open_end_today_never_moves_to_past(self):
        from django.utils import timezone
        today = timezone.localdate().isoformat()
        self.client.post(reverse("add", args=[self.h.pk, "event"]), {
            "title": "Offen heute", "visibility": "shared", "start": today, "end": today,
            "start_time": "00:01", "open_end": "on", "zone": "Europe/Berlin", "date_semantics": "inclusive",
            "frequency": "none", "repeat_count": 1, "operation_id": str(uuid4())})
        self.assertTrue(Event.objects.get(title="Offen heute").open_end)
        page = self.client.get(reverse("dashboard", args=[self.h.pk]) + "?section=today")
        self.assertContains(page, 'data-ends=""')

    def test_calendar_duration_without_dtend(self):
        for start, duration, expected in ((b"DTSTART;VALUE=DATE:20270612", b"P3D", 'name="end" value="2027-06-14"'),
                                          (b"DTSTART;TZID=Europe/Berlin:20270612T143000", b"PT2H30M",
                                           'name="end_time" value="17:00"')):
            ics = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//t//t//EN\r\nBEGIN:VEVENT\r\nUID:d@example.invalid\r\n"
                   b"DTSTAMP:20270101T000000Z\r\nSUMMARY:Feier\r\n" + start + b"\r\nDURATION:" + duration
                   + b"\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
            with self.subTest(duration=duration):
                self.assertContains(self.upload((duration.decode() + ".ics", ics)), expected)

    def test_unchecked_card_stays_unchecked_after_a_form_error(self):
        page = self.upload(("einladung.eml", invitation()))
        failed = self.confirm(page, share=[], title="")
        self.assertEqual(failed.status_code, 400)
        self.assertNotRegex(failed.content.decode(), r'name="share" value="[0-9a-f-]{36}" checked')
