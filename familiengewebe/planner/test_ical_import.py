from unittest.mock import patch
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from .models import Household, Membership, Event, EventInfo, CreationReceipt, Document
from .tests import PlannerClient
from . import ical_import, ical_source
from .ical_source import MAX_FILE, parse_calendar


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

    def rows(self, response):
        return [(row.status, row.entry["fields"]["title"]) for _, rows, _ in response.context["groups"] for row in rows]

    def entries(self, response):
        return [row.entry for _, rows, _ in response.context["groups"] for row in rows]

    def take(self, content, visibility="private"):
        """Preview and confirm; returns the preview."""
        preview = self.preview(content, visibility)
        self.assertEqual(preview.status_code, 200, preview.context.get("error"))
        done = self.confirm(preview.context["token"])
        self.assertEqual((done.status_code, done.context["remaining"]), (200, 0))
        return preview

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
        # The other UID is the same appointment, the known UID changed at its source.
        self.assertEqual(self.rows(new_preview), [("conflict", "Changed"), ("duplicate", "Familientermin")])
        self.assertNotIn("token", new_preview.context)
        self.assertEqual(self.rows(self.preview(ics(entry()))), [("known", "Familientermin")])
        self.assertEqual(Event.objects.get().title, "Familientermin")
        self.assertEqual(Document.objects.filter(owner=self.ma, visibility="private", kind="ics").count(), 1)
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
        self.take(ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270102T143000",
                                   "DTEND;TZID=Europe/Berlin:20270102T153000"])), "shared")
        row = Event.objects.get()
        self.assertEqual(row.zone, "Europe/Berlin")
        self.assertEqual(row.start_at.isoformat(), "2027-01-02T13:30:00+00:00")
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-01-01")
        self.assertEqual(export.status_code, 200)
        self.assertEqual(self.rows(self.preview(export.content, "shared")), [("known", "Familientermin")])
        # Another member's import recognises the shared appointment by title and time.
        self.client.force_login(self.b)
        self.assertEqual(self.rows(self.preview(export.content, "shared")), [("duplicate", "Familientermin")])
        self.client.force_login(self.a)
        row.title = "Umbenannt"
        row.save()
        self.assertEqual(self.rows(self.preview(export.content, "shared")), [("conflict", "Familientermin")])

    def test_open_end_import_and_self_export_roundtrip(self):
        self.take(ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270102T143000"])), "shared")
        self.assertTrue(Event.objects.get().open_end)
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-01-01")
        self.assertNotIn(b"DTEND", export.content)
        self.assertEqual(self.rows(self.preview(export.content, "shared")), [("known", "Familientermin")])

    def test_neutral_export_fields_preserve_event_semantics(self):
        raw = ics(entry(dates=["DTSTART:20270102T100000Z", "DTEND:20270102T110000Z"],
                        extra="STATUS:CONFIRMED\r\nTRANSP:OPAQUE\r\nLOCATION:\r\nDESCRIPTION:"))
        raw = raw.replace(b"BEGIN:VEVENT", b"METHOD:PUBLISH\r\nX-WR-CALNAME:Test\r\nX-WR-TIMEZONE:Europe/Berlin\r\nBEGIN:VEVENT")
        response = self.preview(raw)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.entries(response)[0]["fields"]["zone"], "UTC")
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
        self.assertEqual(self.rows(self.preview(raw, "shared")), [("unsupported", "Familientermin")])
        self.assertFalse(Event.objects.exists())
        self.assertFalse(CreationReceipt.objects.exists())
        preview = self.preview(raw)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(self.confirm(preview.context["token"]).status_code, 200)
        self.assertEqual(Event.objects.get().visibility, "private")
        self.take(ics(entry(uid="shared", title="Other", extra="CLASS:CONFIDENTIAL")), "shared")
        self.assertEqual(Event.objects.filter(visibility="shared").count(), 1)

    def test_unclear_times_are_never_guessed_silently(self):
        for dates in (["DTSTART;TZID=Invalid/Zone:20270102T143000", "DTEND;TZID=Invalid/Zone:20270102T153000"],
                      ["DTSTART;TZID=Europe/Berlin:20270328T023000", "DTEND;TZID=Europe/Berlin:20270328T033000"],
                      ["DTSTART;TZID=Europe/Berlin:20271031T023000", "DTEND;TZID=Europe/Berlin:20271031T033000"],
                      ["DTSTART:20270102T140000Z", "DTEND:20270102T130000Z"],
                      ["DTSTART;VALUE=DATE:20270102", "DTEND:20270102T130000Z"],
                      ["DTSTART;VALUE=DATE:18990102"], ["DTSTART:tomorrow"], ["DTSTART;VALUE=DATE:20270230"]):
            with self.subTest(dates=dates):
                response = self.preview(ics(entry(dates=dates)))
                self.assertEqual(self.rows(response), [("unsupported", "Familientermin")])
                self.assertNotIn("token", response.context)
        self.assertFalse(Event.objects.exists() or Document.objects.exists())

    def test_zones_of_other_programs(self):
        cases = {"TZID=W. Europe Standard Time": "Europe/Berlin", "TZID=/example.net/Europe/Rome": "Europe/Rome",
                 'TZID="Europe/Lisbon"': "Europe/Lisbon", "TZID=Mein Büro": "Europe/Vienna"}
        definition = "BEGIN:VTIMEZONE\r\nTZID:Mein Büro\r\nX-LIC-LOCATION:Europe/Vienna\r\nBEGIN:STANDARD\r\nRRULE:FREQ=YEARLY\r\nEND:STANDARD\r\nEND:VTIMEZONE"
        for source, expected in cases.items():
            with self.subTest(source=source):
                item, = self.entries(self.preview(ics(definition, entry(dates=[f"DTSTART;{source}:20270102T143000"]))))
                self.assertEqual((item["fields"]["zone"], item["notes"]), (expected, []))
        # Different zones for start and end describe one interval.
        item, = self.entries(self.preview(ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270102T100000", "DTEND;TZID=Europe/London:20270102T100000"]))))
        self.assertEqual((item["fields"]["zone"], item["fields"]["end_time"]), ("Europe/Berlin", "11:00"))
        # Floating and second-precise times are taken with a visible note.
        item, = self.entries(self.preview(ics(entry(dates=["DTSTART:20270102T143000", "DTEND:20270102T153059"]))))
        self.assertEqual((item["fields"]["zone"], item["fields"]["end_time"], len(item["notes"])), ("Europe/Berlin", "15:30", 2))

    def test_details_are_kept_and_losses_are_named(self):
        extra = "\r\n".join(["LOCATION:Musterweg 1\\, Musterstadt", "DESCRIPTION:Zeile 1\\nZeile 2\\; Ende", "URL:https://example.invalid/x",
                             'ORGANIZER;CN="Muster, Kim":mailto:kim@example.invalid', "ATTENDEE;ROLE=REQ-PARTICIPANT;CN=Kim:mailto:kim@example.invalid",
                             "ATTENDEE:mailto:robin@example.invalid", "COLOR:#33b679", "CATEGORIES:A,B", "X-OTHER:1",
                             "BEGIN:VALARM", "TRIGGER:-PT15M", "DESCRIPTION:Not this one", "END:VALARM"])
        preview = self.take(ics(entry(extra=extra)), "shared")
        self.assertEqual(self.entries(preview)[0]["notes"], ["Alarm nicht übernommen, es gelten deine Erinnerungen", "Nicht übernommen: CATEGORIES"])
        info = EventInfo.objects.get()
        self.assertEqual((info.location, info.description, info.organizer, info.participants, info.reply),
                         ("Musterweg 1, Musterstadt", "Zeile 1\nZeile 2; Ende\n\nhttps://example.invalid/x", "Muster, Kim", "Kim, robin@example.invalid", ""))
        self.assertEqual(info.event.color, "#33B679")
        page = self.client.get(reverse("event_detail", args=[self.h.pk, info.event.pk]))
        self.assertContains(page, "<dt>Organisation</dt><dd>Muster, Kim</dd>", html=True)
        # Details stay out of exports and calendar subscriptions.
        export = self.client.get(reverse("calendar_export", args=[self.h.pk]) + "?from=2027-01-01")
        self.assertNotIn(b"Muster", export.content)
        long = self.entries(self.preview(ics(entry(uid="long", title="T" * 300, extra="DESCRIPTION:" + "x" * 6000))))[0]
        self.assertEqual((len(long["fields"]["title"]), len(long["info"]["description"]), long["notes"]), (200, 5000, ["Langer Text gekürzt"]))

    def test_series_with_exclusions_and_changed_occurrences(self):
        dates = ["DTSTART;TZID=Europe/Berlin:20270107T190000", "DTEND;TZID=Europe/Berlin:20270107T203000"]
        rule = "RRULE:FREQ=WEEKLY;UNTIL=20270204T225959Z;INTERVAL=1;BYDAY=TH"
        moved = entry(title="Verlegt", dates=["DTSTART;TZID=Europe/Berlin:20270122T180000", "DTEND;TZID=Europe/Berlin:20270122T190000"],
                      extra="RECURRENCE-ID;TZID=Europe/Berlin:20270121T190000")
        cancelled = entry(dates=dates, extra="STATUS:CANCELLED\r\nRECURRENCE-ID:20270128T180000Z")
        raw = ics(entry(dates=dates, extra=rule + "\r\nEXDATE;TZID=Europe/Berlin:20270114T190000,20270115T190000"), moved, cancelled)
        self.take(raw, "shared")
        row = Event.objects.get()
        self.assertEqual((row.frequency, row.repeat_count, row.cancelled_dates), ("weekly", 5, ["2027-01-14", "2027-01-28"]))
        self.assertEqual(list(row.occurrence_overrides), ["2027-01-21"])
        snap = self.client.get(reverse("snapshot", args=[self.h.pk]) + "?from=2027-01-01&days=31").json()
        self.assertEqual([(e["occurrence_date"], e["title"], e["start_at"]) for e in snap["events"]["items"]],
                         [("2027-01-07", "Familientermin", "2027-01-07T18:00:00Z"), ("2027-01-21", "Verlegt", "2027-01-22T17:00:00Z")])
        self.assertEqual(self.rows(self.preview(raw, "shared")), [("known", "Familientermin")])
        # The same series from another source, and one of its days as a single event.
        self.assertEqual(self.rows(self.preview(raw.replace(b"source-1", b"source-2"), "shared")), [("duplicate", "Familientermin")])
        self.assertEqual(self.rows(self.preview(ics(entry(uid="s", dates=dates)), "shared")), [("duplicate", "Familientermin")])
        longer = ics(entry(uid="l", dates=[d.replace("20270107", "20261231") for d in dates], extra="RRULE:FREQ=WEEKLY"))
        self.assertEqual(self.rows(self.preview(longer, "shared")), [("conflict", "Familientermin")])
        other_time = ics(entry(uid="o", dates=[d.replace("T19", "T09").replace("T20", "T10") for d in dates], extra="RRULE:FREQ=WEEKLY"))
        self.assertEqual(self.rows(self.preview(other_time, "shared")), [("new", "Familientermin")])

    def test_rules_are_split_only_without_changing_their_days(self):
        def shape(rule, start="20270104"):
            preview = self.preview(ics(entry(dates=["DTSTART;VALUE=DATE:" + start], extra="RRULE:" + rule)))
            self.assertEqual(preview.status_code, 200)
            row, = [r for _, rows, _ in preview.context["groups"] for r in rows][:1]
            return row.status, [(e["part"], e["fields"]["start"], e["frequency"], e["repeat_count"]) for e in self.entries(preview)]
        self.assertEqual(shape("FREQ=DAILY"), ("new", [("", "2027-01-04", "daily", None)]))
        self.assertEqual(shape("FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=4"), ("new", [("", "2027-01-04", "yearly", None)]))
        self.assertEqual(shape("FREQ=MONTHLY;COUNT=1"), ("new", [("", "2027-01-04", "none", 1)]))
        self.assertEqual(shape("FREQ=WEEKLY;BYDAY=WE,MO;WKST=MO"),
                         ("new", [("", "2027-01-04", "weekly", None), ("2027-01-06", "2027-01-06", "weekly", None)]))
        self.assertEqual(shape("FREQ=WEEKLY;BYDAY=MO,WE;COUNT=5"),
                         ("new", [("", "2027-01-04", "weekly", 3), ("2027-01-06", "2027-01-06", "weekly", 2)]))
        self.assertEqual(shape("FREQ=WEEKLY;COUNT=150"),
                         ("new", [("", "2027-01-04", "weekly", 100), ("2028-12-04", "2028-12-04", "weekly", 50)]))
        self.assertEqual(shape("FREQ=WEEKLY;INTERVAL=2;UNTIL=20270201"),
                         ("new", [("" if not n else day, day, "none", 1) for n, day in enumerate(["2027-01-04", "2027-01-18", "2027-02-01"])]))
        self.assertEqual(shape("FREQ=MONTHLY;BYDAY=1MO;COUNT=2")[1][1], ("2027-02-01", "2027-02-01", "none", 1))
        for rule in ("FREQ=WEEKLY;INTERVAL=2", "FREQ=HOURLY", "FREQ=DAILY;COUNT=99999", "FREQ=DAILY;COUNT=0", "FREQ=WEEKLY;BYDAY=XX",
                     "COUNT=3", "FREQ=DAILY;INTERVAL=2;COUNT=101", "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=2", "FREQ=DAILY;UNTIL=x"):
            with self.subTest(rule=rule):
                self.assertEqual(shape(rule)[0], "unsupported")

    def test_one_bad_entry_does_not_block_the_others(self):
        raw = ics(entry(uid="a", title="Erster"), entry(uid="b", extra="STATUS:CANCELLED"), entry(uid="c"), entry(uid="c"),
                  entry(uid="d", title="Zweiter", extra="STATUS:TENTATIVE"), entry(uid="e", title="Erster"))
        preview = self.take(raw)
        self.assertEqual(self.rows(preview), [("new", "Erster"), ("new", "Zweiter"), ("unsupported", "Familientermin"),
                                              ("unsupported", "Familientermin"), ("duplicate", "Erster")])
        self.assertEqual(sorted(Event.objects.values_list("title", flat=True)), ["Erster", "Zweiter"])

    def test_costly_rules_and_many_equal_series_are_bounded(self):
        rule = "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3"
        many = parse_calendar(ics(*(entry(f"never-{n}@example.invalid", extra=rule) for n in range(7)), entry("ok")), "private")
        self.assertIn("zu viele besondere Wiederholungsregeln", many[6]["problem"])
        self.assertEqual(many[7]["problem"], "")
        self.assertEqual(parse_calendar(ics(entry(extra=rule)), "private")[0]["problem"],
                         "Die Wiederholungsregel ergibt keinen Termin.")
        leap = parse_calendar(ics(entry(extra="RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29;UNTIL=20400101")), "private")
        self.assertEqual([e["fields"]["start"] for e in leap], ["2027-01-02", "2028-02-29", "2032-02-29", "2036-02-29"])
        with patch.object(ical_import, "MAX_SIMILAR", 1):
            rows = ical_import.plan_import(self.ma, parse_calendar(ics(*(
                entry(f"{n}@example.invalid", dates=[f"DTSTART;VALUE=DATE:2027010{n}"], extra="RRULE:FREQ=WEEKLY")
                for n in range(1, 5))), "private"), "private")
        self.assertEqual([row.status for row in rows], ["new", "new", "unsupported", "unsupported"])

    def test_large_import_resumes_after_an_interruption(self):
        raw = ics(*(entry(uid=str(n), title=f"Termin {n}") for n in range(230)))
        self.assertGreater(len(raw), 30000)
        token = self.preview(raw).context["token"]
        with patch("familiengewebe.planner.import_views.MAX_SECONDS", 0):
            first = self.confirm(token)
            self.assertEqual((first.context["created"], first.context["remaining"], Event.objects.count()), (100, 130, 100))
            self.assertContains(first, "Import fortsetzen")
        with patch("familiengewebe.planner.ical_import.create_entry", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.confirm(first.context["token"])
        self.assertEqual(Event.objects.count(), 100)
        last = self.confirm(first.context["token"])
        self.assertEqual((last.context["created"], last.context["remaining"]), (130, 0))
        self.assertEqual((Event.objects.count(), CreationReceipt.objects.count()), (230, 230))
        self.assertEqual({status for status, _ in self.rows(self.preview(raw))}, {"known"})

    def test_confirmation_never_exceeds_the_preview(self):
        Event.objects.create(owner=self.ma, title="Familientermin", start="2027-01-02", end="2027-01-03", visibility="private")
        token = self.preview(ics(entry(), entry(uid="n", title="Neu"))).context["token"]
        Event.objects.all().delete()
        self.assertEqual(self.confirm(token).context["created"], 1)
        self.assertEqual(Event.objects.get().title, "Neu")

    def test_shared_import_respects_the_subscription_limit(self):
        raw = ics(*(entry(uid=str(n), title=f"Termin {n}") for n in range(3)))
        with patch("familiengewebe.planner.ical_import.MAX_CANDIDATES", 2):
            self.assertEqual(self.preview(raw, "shared").status_code, 400)
        with patch("familiengewebe.planner.ical_import.MAX_PROJECTED", 2):
            self.assertEqual(self.preview(raw, "shared").status_code, 400)
            self.assertEqual(self.preview(raw).status_code, 200)
        endless = ics(entry(uid="weekly", title="Woche", extra="RRULE:FREQ=WEEKLY"))
        with patch("familiengewebe.planner.ical_import.MAX_PROJECTED", 50):
            self.assertEqual(self.preview(endless, "shared").status_code, 400)

    def test_private_import_never_blocks_the_calendar_view(self):
        years = [f"DTSTART;VALUE=DATE:20{n}0102" for n in (27, 28, 29, 31)]
        with patch("familiengewebe.planner.ical_import.MAX_CANDIDATES", 2):
            self.assertEqual(self.preview(ics(*(entry(uid=y, title=y, dates=[y]) for y in years))).status_code, 200)
            self.assertEqual(self.preview(ics(*(entry(uid=y, title=y, dates=[y], extra="RRULE:FREQ=YEARLY")
                                               for y in years))).status_code, 400)

    def test_unreadable_lines_affect_only_their_own_entry(self):
        rows = parse_calendar(ics(entry("a", extra="X-MY_PROP:1"), entry("b", extra="RRULE FREQ=DAILY"), entry("c")), "private")
        self.assertEqual([row["problem"] for row in rows], ["", "Eine wichtige Angabe ist in der Quelle nicht lesbar.", ""])
        self.assertEqual(rows[0]["notes"], ["Unlesbare Zeilen ausgelassen: X-MY_PROP"])

    def test_limits_and_exclusions_follow_the_time_of_the_series(self):
        def days(rule, start="DTSTART;VALUE=DATE:20270104", extra=()):
            rows = parse_calendar(ics(entry(dates=[start], extra="\r\n".join(["RRULE:" + rule, *extra]))), "private")
            return [(r["fields"]["start"], r["frequency"], r["repeat_count"], r["cancelled"]) for r in rows]
        # 18 January begins in Berlin at 23:00 UTC on the day before.
        self.assertEqual(days("FREQ=WEEKLY;UNTIL=20270117T230000Z", extra=["EXDATE:20270110T230000Z"]),
                         [("2027-01-04", "weekly", 3, ["2027-01-11"])])
        self.assertEqual(days("FREQ=WEEKLY;UNTIL=20270204T190000", "DTSTART;TZID=America/New_York:20270107T190000"),
                         [("2027-01-07", "weekly", 5, [])])
        # The first appointment counts even when the rule skips it.
        self.assertEqual(days("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO;COUNT=3", "DTSTART;VALUE=DATE:20270106"),
                         [("2027-01-06", "none", 1, []), ("2027-01-18", "none", 1, []), ("2027-02-01", "none", 1, [])])
        self.assertEqual(days("FREQ=WEEKLY;BYDAY=MO", "DTSTART;VALUE=DATE:20270106"),
                         [("2027-01-06", "none", 1, []), ("2027-01-11", "weekly", None, [])])
        self.assertEqual(days("FREQ=YEARLY;BYMONTHDAY=4"), [("2027-01-04", "monthly", None, [])])
        dead = parse_calendar(ics(*(entry(str(n), extra="RRULE:FREQ=WEEKLY;UNTIL=20261201") for n in range(20)), entry("ok")), "private")
        self.assertEqual({row["problem"] for row in dead[:20]}, {"Die Serie endet in der Quelle vor ihrem ersten Termin."})
        self.assertEqual(dead[20]["problem"], "")

    def test_many_exclusions_stay_cheap(self):
        with patch("familiengewebe.planner.ical_source.occurrence_days", wraps=ical_source.occurrence_days) as expand:
            row = parse_calendar(ics(entry(extra="RRULE:FREQ=DAILY;COUNT=100\r\nEXDATE;VALUE=DATE:" + ",".join(
                f"2027{m:02}{d:02}" for m in range(1, 13) for d in range(2, 29)))), "private")[0]
            self.assertLess(expand.call_count, 5)
        self.assertEqual(len(row["cancelled"]), 91)
        with patch("familiengewebe.planner.ical_source.MAX_EXDATES", 1):
            self.assertIn("Zu viele Ausnahmen", parse_calendar(ics(entry(
                extra="RRULE:FREQ=DAILY\r\nEXDATE;VALUE=DATE:20270103,20270104")), "private")[0]["problem"])

    def test_changed_details_of_a_known_entry_are_shown(self):
        self.take(ics(entry(extra="LOCATION:Praxis A")))
        self.assertEqual(self.rows(self.preview(ics(entry(extra="LOCATION:Praxis A")))), [("known", "Familientermin")])
        self.assertEqual(self.rows(self.preview(ics(entry(extra="LOCATION:Praxis B")))), [("conflict", "Familientermin")])
        self.assertEqual(EventInfo.objects.get().location, "Praxis A")

    def test_days_of_a_duration_keep_the_wall_time(self):
        for duration, end in (("P1D", "12:00"), ("PT24H", "13:00")):
            row, = parse_calendar(ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270327T120000", "DURATION:" + duration])), "private")
            self.assertEqual((row["fields"]["end"], row["fields"]["end_time"]), ("2027-03-28", end))
        series, = parse_calendar(ics(entry(dates=["DTSTART;TZID=Europe/Berlin:20270327T120000", "DURATION:PT24H"],
                                           extra="RRULE:FREQ=DAILY;COUNT=3")), "private")
        self.assertEqual((series["fields"]["end_time"], len(series["notes"])), ("12:00", 1))

    def test_equal_series_with_other_exceptions_is_a_conflict(self):
        rule = "RRULE:FREQ=WEEKLY;COUNT=4"
        self.take(ics(entry(extra=rule + "\r\nEXDATE;VALUE=DATE:20270109")))
        same = entry(uid="other", extra=rule + "\r\nEXDATE;VALUE=DATE:20270109")
        self.assertEqual(self.rows(self.preview(ics(same))), [("duplicate", "Familientermin")])
        self.assertEqual(self.rows(self.preview(ics(entry(uid="other", extra=rule)))), [("conflict", "Familientermin")])

    def test_endless_series_are_compared_with_moved_and_rare_days(self):
        moved = entry("a", dates=["RECURRENCE-ID;VALUE=DATE:20270104", "DTSTART;VALUE=DATE:20270105"])
        self.take(ics(entry("a", dates=["DTSTART;VALUE=DATE:20270104"], extra="RRULE:FREQ=WEEKLY"), moved))
        single = self.preview(ics(entry("b", dates=["DTSTART;VALUE=DATE:20270105"])))
        self.assertEqual(self.rows(single), [("duplicate", "Familientermin")])
        self.take(ics(entry("c", title="Jahrestag", dates=["DTSTART;VALUE=DATE:20270101"], extra="RRULE:FREQ=YEARLY")))
        daily = entry("d", title="Jahrestag", dates=["DTSTART;VALUE=DATE:20270102"], extra="RRULE:FREQ=DAILY")
        self.assertEqual(self.rows(self.preview(ics(daily))), [("conflict", "Jahrestag")])

    def test_renamed_occurrences_are_compared_by_their_own_title(self):
        renamed = entry("a", title="Arzt", dates=["RECURRENCE-ID;VALUE=DATE:20270111", "DTSTART;VALUE=DATE:20270111"])
        for uid, rule in (("a", "RRULE:FREQ=WEEKLY"), ("a", "RRULE:FREQ=WEEKLY;COUNT=5")):
            with self.subTest(rule=rule):
                Event.objects.all().delete()
                CreationReceipt.objects.all().delete()
                self.take(ics(entry(uid, dates=["DTSTART;VALUE=DATE:20270104"], extra=rule), renamed))
                day = ["DTSTART;VALUE=DATE:20270111"]
                self.assertEqual(self.rows(self.preview(ics(entry("b", dates=day), entry("c", title="Arzt", dates=day)))),
                                 [("new", "Familientermin"), ("duplicate", "Arzt")])

    def test_copy_of_a_long_cancelled_series_is_a_duplicate(self):
        from datetime import date, timedelta
        days = ",".join((date(2027, 1, 4) + timedelta(weeks=n)).strftime("%Y%m%d") for n in range(101))
        def copy(uid):
            return ics(entry(uid, dates=["DTSTART;VALUE=DATE:20270104"], extra="RRULE:FREQ=WEEKLY\r\nEXDATE;VALUE=DATE:" + days))
        self.take(copy("a"))
        self.assertEqual(self.rows(self.preview(copy("b"))), [("duplicate", "Familientermin")])

    def test_parts_of_one_series_never_conflict_with_each_other(self):
        time = "DTSTART;TZID=Europe/Berlin:20270104T100000"
        moved = entry(dates=["RECURRENCE-ID;TZID=Europe/Berlin:20270104T100000", "DTSTART;TZID=Europe/Berlin:20270106T100000"])
        preview = self.preview(ics(entry(dates=[time], extra="RRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=6"), moved))
        self.assertEqual([status for status, _ in self.rows(preview)], ["new", "new"])

    def test_confirmation_csrf_expiry_and_live_membership(self):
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

    def test_malformed_files_rejected_without_writes(self):
        cases = [
            b"", b"x" * (MAX_FILE + 1), b"BEGIN:VCALENDAR\r\n", b"\xff", b"hello", ics(), ics(entry()) + ics(entry()),
            ics(entry()).replace(b"END:VEVENT", b"END:VTODO"), ics(entry()).replace(b"VERSION:2.0", b"VERSION:1.0"),
            ics(entry()).replace(b"BEGIN:VEVENT", b"BEGIN"), ics(entry(title="a\x01b")), ics(entry(title="x" * 70000)),
            ics(entry()).replace(b"BEGIN:VEVENT", b"METHOD:REQUEST\r\nBEGIN:VEVENT"),
            ics(entry()).replace(b"BEGIN:VEVENT", b"METHOD:CANCEL\r\nBEGIN:VEVENT"),
            ics(entry()).replace(b"BEGIN:VEVENT", b"CALSCALE:JULIAN\r\nBEGIN:VEVENT"),
            ics(*(entry(uid=str(i)) for i in range(1001))),
        ]
        for n, content in enumerate(cases):
            with self.subTest(case=n):
                self.assertEqual(self.preview(content).status_code, 400)
        self.assertFalse(Event.objects.exists() or CreationReceipt.objects.exists() or Document.objects.exists())


from django.test import TransactionTestCase
from django.db import connection, connections, transaction
from threading import Thread
from queue import Queue
from time import monotonic, sleep
from unittest import skipUnless
from .ical_import import import_events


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
