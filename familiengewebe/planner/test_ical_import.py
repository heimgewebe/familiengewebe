from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import Household, Membership, Event, CreationReceipt
from .tests import PlannerClient
from .ical_import import MAX_FILE


def ics(*entries):
    return ("\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Synthetic Test//EN",
                       *entries, "END:VCALENDAR", ""])).encode()


def entry(uid="source-1@example.invalid", title="Familientermin", dates=None, extra=""):
    return "\r\n".join(["BEGIN:VEVENT", "UID:" + uid, "SUMMARY:" + title,
                       "DTSTAMP:20261202T100000Z",
                       *(dates or ["DTSTART;VALUE=DATE:20270102", "DTEND;VALUE=DATE:20270103"]),
                       *([extra] if extra else []), "END:VEVENT"])


class CalendarImportTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        User = get_user_model()
        self.a, self.b, self.c = [User.objects.create_user(username=n) for n in ("import-a", "import-b", "import-c")]
        self.h = Household.objects.create(name="Synthetic")
        other = Household.objects.create(name="Other")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        Membership.objects.create(user=self.c, household=other)
        self.url = reverse("calendar_import", args=[self.h.pk])
        self.client.force_login(self.a)

    def preview(self, content, visibility=None):
        data = {"action": "preview", "calendar": SimpleUploadedFile("test.ics", content, "text/calendar")}
        if visibility:
            data["visibility"] = visibility
        return self.client.post(self.url, data)

    def confirm(self, token):
        return self.client.post(self.url, {"action": "confirm", "token": token})

    def test_preview_private_idempotency_and_conflict_atomicity(self):
        response = self.preview(ics(entry()))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["visibility"], "private")
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(response["Cache-Control"], "no-store")
        token = response.context["token"]
        self.assertEqual(self.confirm(token).status_code, 200)
        self.assertEqual(self.confirm(token).status_code, 200)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(CreationReceipt.objects.count(), 1)
        row = Event.objects.get()
        self.assertEqual(row.owner, self.ma)
        self.assertEqual(row.visibility, "private")
        new_preview = self.preview(ics(entry(uid="new"), entry(title="Changed")))
        self.assertEqual(new_preview.status_code, 200)
        self.assertEqual(self.confirm(new_preview.context["token"]).status_code, 409)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(CreationReceipt.objects.count(), 1)
        self.assertEqual(Event.objects.get().title, "Familientermin")
        row.removed = True
        row.save(update_fields=["removed"])
        self.assertEqual(self.confirm(token).status_code, 200)
        self.assertTrue(Event.objects.get().removed)

    def test_visibility_membership_and_tamper(self):
        response = self.preview(ics(entry()), "shared")
        self.assertEqual(response.status_code, 200)
        token = response.context["token"]
        self.assertEqual(self.confirm(token + "x").status_code, 400)
        self.client.force_login(self.b)
        self.assertEqual(self.confirm(token).status_code, 400)
        self.client.force_login(self.c)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.confirm(token).status_code, 404)
        self.client.force_login(self.a)
        self.assertEqual(self.confirm(token).status_code, 200)
        self.assertEqual(Event.objects.get().visibility, "shared")
        self.client.force_login(self.b)
        snap = reverse("snapshot", args=[self.h.pk]) + "?from=2027-01-01"
        self.assertEqual(self.client.get(snap).json()["events"]["items"][0]["title"], "Familientermin")

    def test_timezone_and_self_export_roundtrip(self):
        payload = ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270102T143000",
                                   "DTEND;TZID=Europe/Berlin:20270102T153000"]))
        preview = self.preview(payload, "shared")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        row = Event.objects.get()
        self.assertEqual(row.zone, "Europe/Berlin")
        self.assertEqual(row.start_at.isoformat(), "2027-01-02T13:30:00+00:00")
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-01-01")
        self.assertEqual(export.status_code, 200)
        preview = self.preview(export.content, "shared")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        self.assertEqual(Event.objects.count(), 1)

    def test_open_end_import_and_self_export_roundtrip(self):
        payload = ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270102T143000"]))
        preview = self.preview(payload, "shared")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        row = Event.objects.get()
        self.assertTrue(row.open_end)
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-01-01")
        self.assertNotIn(b"DTEND", export.content)
        preview = self.preview(export.content, "shared")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        self.assertEqual(Event.objects.count(), 1)

    def test_neutral_export_fields_preserve_event_semantics(self):
        raw = ics(entry(dates=["DTSTART:20270102T100000Z", "DTEND:20270102T110000Z"],
                        extra="STATUS:CONFIRMED\r\nTRANSP:OPAQUE\r\nLOCATION:\r\nDESCRIPTION:"))
        raw = raw.replace(b"BEGIN:VEVENT", b"METHOD:PUBLISH\r\nX-WR-CALNAME:Test\r\nX-WR-TIMEZONE:Europe/Berlin\r\nBEGIN:VEVENT")
        response = self.preview(raw)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["items"][0]["zone"], "UTC")
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(self.confirm(response.context["token"]).status_code, 200)
        row = Event.objects.get()
        self.assertEqual(row.title, "Familientermin")
        self.assertEqual(row.visibility, "private")
        self.assertEqual(row.start_at.isoformat(), "2027-01-02T10:00:00+00:00")
        self.assertEqual(row.end_at.isoformat(), "2027-01-02T11:00:00+00:00")
        self.assertEqual(CreationReceipt.objects.count(), 1)

    def test_private_source_classification_cannot_be_imported_as_shared(self):
        raw = ics(entry(extra="CLASS:PRIVATE"))
        self.assertEqual(self.preview(raw, "shared").status_code, 400)
        self.assertEqual(self.preview(ics(entry(extra="CLASS:INVALID"))).status_code, 400)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(CreationReceipt.objects.exists())
        preview = self.preview(raw)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        self.assertEqual(Event.objects.get().visibility, "private")
        shared = self.preview(ics(entry(uid="shared", extra="CLASS:CONFIDENTIAL")), "shared")
        self.assertEqual(shared.status_code, 200)
        self.assertEqual(self.confirm(shared.context["token"]).status_code, 200)
        self.assertEqual(Event.objects.filter(visibility="shared").count(), 1)

    def test_invalid_times_rejected_before_external_parser(self):
        from unittest.mock import patch
        from icalendar import Calendar
        cases = [
            ics(entry(dates=["DTSTART;TZID=Invalid/Zone:20270102T143000",
                             "DTEND;TZID=Invalid/Zone:20270102T153000"])),
            ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270328T023000",
                             "DTEND;TZID=Europe/Berlin:20270328T033000"])),
            ics(entry(dates=["DTSTART:20270102T143000", "DTEND:20270102T153000"])),
            ics(entry(dates=["DTSTART:20270102T143001Z", "DTEND:20270102T153000Z"])),
        ]
        for raw in cases:
            with self.subTest(raw=raw), patch.object(Calendar, "from_ical") as parser:
                self.assertEqual(self.preview(raw).status_code, 400)
                parser.assert_not_called()
        self.assertFalse(Event.objects.exists())

    def test_confirmation_csrf_expiry_and_live_membership(self):
        from unittest.mock import patch
        import time

        client = PlannerClient(enforce_csrf_checks=True)
        client.force_login(self.a)
        self.assertEqual(client.get(self.url).status_code, 200)
        csrf = client.cookies["csrftoken"].value
        preview = client.post(self.url, {
            "action": "preview", "csrfmiddlewaretoken": csrf,
            "calendar": SimpleUploadedFile("test.ics", ics(entry()), "text/calendar"),
        })
        self.assertEqual(preview.status_code, 200)
        token = preview.context["token"]
        self.assertEqual(client.post(self.url, {"action": "confirm", "token": token}).status_code, 403)
        data = {"action": "confirm", "token": token, "csrfmiddlewaretoken": csrf}
        future = time.time() + 901
        with patch("django.core.signing.time.time", return_value=future):
            self.assertEqual(client.post(self.url, data).status_code, 400)
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        self.assertEqual(client.post(self.url, data).status_code, 404)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(CreationReceipt.objects.exists())
        self.ma.active = True
        self.ma.save(update_fields=["active"])
        self.assertEqual(client.post(self.url, data).status_code, 200)
        self.assertEqual(client.post(self.url, data).status_code, 200)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(CreationReceipt.objects.count(), 1)

    def test_malformed_or_unsupported_rejected_without_writes(self):
        cases = [
            b"x" * (MAX_FILE + 1), b"BEGIN:VCALENDAR\r\n", b"\xff",
            ics(entry(extra="RRULE:FREQ=DAILY;COUNT=999999999")),
            ics(entry(extra="BEGIN:VALARM\r\nREPEAT:999999999\r\nEND:VALARM")),
            ics(entry(extra="DESCRIPTION:Not representable")),
            ics(entry(extra="LOCATION:Not representable")),
            ics(entry(extra="STATUS:CANCELLED")),
            ics(entry(extra="STATUS:TENTATIVE")),
            ics(entry(extra="TRANSP:TRANSPARENT")),
            ics(entry()).replace(b"BEGIN:VEVENT", b"METHOD:REQUEST\r\nBEGIN:VEVENT"),
            ics(entry()).replace(b"BEGIN:VEVENT", b"METHOD:CANCEL\r\nBEGIN:VEVENT"),
            ics(entry(dates=["DTSTART:20270102T143000", "DTEND:20270102T153000"])).replace(
                b"BEGIN:VEVENT", b"X-WR-TIMEZONE:Europe/Berlin\r\nBEGIN:VEVENT"),
            ics(entry(extra="ATTACH:https://example.invalid/never-fetch")),
            ics(entry(extra="SUMMARY:duplicate")),
            ics(entry(), entry()),
            ics(*(entry(uid=str(i)) for i in range(101))),
            ics(entry(dates=["DTSTART:20270102T143000", "DTEND:20270102T153000"])),
            ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270328T023000",
                             "DTEND;TZID=Europe/Berlin:20270328T033000"])),
            ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20271031T023000",
                             "DTEND;TZID=Europe/Berlin:20271031T033000"])),
        ]
        for n, content in enumerate(cases):
            with self.subTest(case=n):
                self.assertEqual(self.preview(content).status_code, 400)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(CreationReceipt.objects.count(), 0)


from django.test import TransactionTestCase
from django.db import connection, connections, transaction
from threading import Thread
from queue import Queue
from time import monotonic, sleep
from unittest import skipUnless
from .ical_import import import_events, parse_calendar


@skipUnless(connection.vendor == "postgresql", "real concurrent PostgreSQL transaction test")
class ConcurrentImportTests(TransactionTestCase):
    def test_import_batches_serialize_and_deduplicate(self):
        h = Household.objects.create(name="Synthetic import race")
        user = get_user_model().objects.create_user(username="import-race")
        member = Membership.objects.create(user=user, household=h)
        items = parse_calendar(ics(entry()), "private")
        ready = Queue()
        results = []
        errors = []

        def worker():
            try:
                current = Membership.objects.get(pk=member.pk)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    ready.put(cursor.fetchone()[0])
                import_events(current, items, "private")
                results.append(True)
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        thread = Thread(target=worker, daemon=True)
        try:
            with transaction.atomic():
                import_events(member, items, "private")
                thread.start()
                pid = ready.get(timeout=5)
                deadline = monotonic() + 5
                blocked = False
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                        blocked = cursor.fetchone()[0]
                    if blocked:
                        break
                    sleep(.02)
                self.assertTrue(blocked, "second import did not wait for first")
        finally:
            if thread.ident is not None:
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [True])
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(CreationReceipt.objects.count(), 1)

    def test_concurrent_shared_imports_allow_recipient_fk_checks(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from unittest.mock import patch
        from .models import ChangeNotice
        from .services import create_entry

        h = Household.objects.create(name="Synthetic shared import race")
        members = [Membership.objects.create(household=h, user=get_user_model().objects.create_user(
            username=f"import-shared-{n}")) for n in range(2)]
        items = parse_calendar(ics(entry()), "shared")
        barrier = Barrier(2)

        def create_after_both_members_locked(*args, **kwargs):
            # import_events already holds its own membership row lock here.
            barrier.wait(timeout=8)
            return create_entry(*args, **kwargs)

        def worker(member):
            try:
                import_events(member, items, "shared")
            finally:
                connections.close_all()

        with patch("familiengewebe.planner.ical_import.create_entry",
                   side_effect=create_after_both_members_locked):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(worker, member) for member in members]
                for result in results:
                    result.result(timeout=15)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(CreationReceipt.objects.count(), 2)
        self.assertEqual(set(ChangeNotice.objects.values_list("member_id", "category")),
                         {(member.pk, "events") for member in members})
