"""Series without end: explicit meaning, bounded work, unchanged finite series (issue 68)."""
from base64 import b64encode
from datetime import date, datetime, time, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from dateutil.rrule import rrule
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from icalendar import Calendar

from . import calendar_core as core
from .briefing import build_briefing
from .calendar_devices import issue_device
from .models import Event, EventInfo, Household, Membership
from .reminders import claim, targets
from .services import calendar, reply_deadlines
from .tests import PlannerClient


def series(start, end=None, frequency="weekly", **extra):
    values = dict(pk="synthetic", owner_id=1, revision=1, visibility="shared", title="Synthetic",
                  start=start, end=end or start + timedelta(days=1), start_at=None, end_at=None, zone="",
                  frequency=frequency, repeat_count=None, cancelled_dates=[], occurrence_overrides={},
                  color="", important=False, warning_minutes=None, open_end=False)
    return SimpleNamespace(**{**values, **extra})


def timed(day, begin, finish, frequency="weekly", zone="Europe/Berlin", **extra):
    tz = core.event_zone(zone)
    return series(day, day, frequency, zone=zone, start_at=core.local_instant(day, begin, tz),
                  end_at=core.local_instant(day, finish, tz), **extra)


class EndlessExpansionTests(SimpleTestCase):
    def test_rule_matches_rrule_for_every_frequency(self):
        for start in (date(2027, 1, 1), date(2027, 1, 31), date(2028, 2, 29), date(2027, 12, 31)):
            for frequency, rule in core.FREQUENCIES.items():
                expected = [d.date() for d in rrule(rule, dtstart=datetime.combine(start, time()),
                                                    until=datetime(2036, 12, 31))]
                self.assertEqual(list(core.series_days(start, frequency, start, date(2036, 12, 31))), expected)
                for first, last in ((date(2030, 2, 1), date(2031, 3, 1)), (date(2032, 2, 29), date(2032, 2, 29)),
                                    (date(2020, 1, 1), start), (date(2020, 1, 1), date(2021, 1, 1))):
                    with self.subTest(start=start, frequency=frequency, first=first):
                        self.assertEqual(list(core.series_days(start, frequency, first, last)),
                                         [d for d in expected if first <= d <= last])

    def test_window_across_year_boundary_far_from_start(self):
        row = series(date(1990, 1, 1), frequency="daily")
        days = [o.start for o in core.expand(row, date(2098, 12, 30), date(2099, 1, 3))]
        self.assertEqual(days, [date(2098, 12, 30), date(2098, 12, 31), date(2099, 1, 1), date(2099, 1, 2)])

    def test_work_depends_on_window_not_on_age(self):
        row = series(date(1900, 1, 1), frequency="daily")
        steps = 0
        original = core.series_days

        def counted(*args):
            nonlocal steps
            for day in original(*args):
                steps += 1
                yield day
        with patch.object(core, "series_days", counted):
            self.assertEqual(len(list(core.expand(row, date(2090, 1, 1), date(2090, 1, 8)))), 7)
            self.assertLess(steps, 20)
            steps = 0
            self.assertEqual(core.next_occurrence(row, date(2090, 1, 1)).start, date(2090, 1, 1))
            self.assertLess(steps, 10)

    def test_window_is_mandatory_and_horizon_is_final(self):
        row = series(date(2027, 1, 1), frequency="daily")
        with self.assertRaises(ValueError):
            core.expand(row)
        with self.assertRaises(ValueError):
            core.expand(row, date(2027, 1, 1))
        self.assertEqual(len(list(core.expand(row, date(2100, 12, 30), date(2101, 2, 1)))), 2)
        self.assertIsNone(core.next_occurrence(row, date(2101, 1, 1)))
        with self.assertRaises(ValueError):
            list(core.expand(series(date(2027, 1, 1), frequency="none"), date(2027, 1, 1), date(2027, 1, 2)))

    def test_long_occurrence_reaches_into_window(self):
        row = series(date(2027, 1, 1), date(2027, 1, 21), "monthly")
        self.assertEqual([o.start for o in core.expand(row, date(2030, 5, 20), date(2030, 5, 21))], [date(2030, 5, 1)])
        self.assertEqual(list(core.expand(row, date(2030, 5, 21), date(2030, 5, 22))), [])

    def test_nonexistent_spring_time_moves_forward_and_neighbours_stay(self):
        row = timed(date(2027, 3, 21), time(2, 30), time(3, 15))
        got = list(core.expand(row, date(2027, 3, 21), date(2027, 4, 5)))
        self.assertEqual([o.start_at.isoformat() for o in got],
                         ["2027-03-21T01:30:00+00:00", "2027-03-28T01:30:00+00:00", "2027-04-04T00:30:00+00:00"])
        # 03:15 already lies before the shifted 03:30, so the duration is kept.
        self.assertEqual([(o.end_at - o.start_at).seconds // 60 for o in got], [45, 45, 45])
        self.assertEqual([o.occurrence_date for o in got], ["2027-03-21", "2027-03-28", "2027-04-04"])

    def test_ambiguous_autumn_time_is_the_first_one_and_neighbours_stay(self):
        row = timed(date(2027, 10, 24), time(2, 30), time(2, 45))
        got = list(core.expand(row, date(2027, 10, 24), date(2027, 11, 8)))
        self.assertEqual([o.start_at.isoformat() for o in got],
                         ["2027-10-24T00:30:00+00:00", "2027-10-31T00:30:00+00:00", "2027-11-07T01:30:00+00:00"])
        self.assertTrue(all(o.end_at > o.start_at for o in got))

    def test_every_clock_change_yields_one_valid_occurrence(self):
        for zone in ("Europe/Berlin", "America/New_York", "Australia/Lord_Howe"):
            for clock in (time(1, 45), time(2, 0), time(2, 30)):
                row = timed(date(2027, 1, 3), clock, time(3, 0), "daily", zone)
                got = list(core.expand(row, date(2028, 1, 1), date(2029, 1, 1)))
                self.assertEqual(len({o.occurrence_date for o in got}), len(got))
                self.assertGreaterEqual(len(got), 366)
                self.assertTrue(all(o.end_at > o.start_at for o in got))

    def test_finite_series_stays_strict(self):
        row = timed(date(2027, 3, 21), time(2, 30), time(3, 15), repeat_count=2)
        with self.assertRaises(ValueError):
            list(core.expand(row))

    def test_moved_occurrence_appears_only_in_its_new_window(self):
        value = {"title": "Moved", "start": "2029-07-04", "end": "2029-07-05",
                 "start_at": None, "end_at": None, "zone": ""}
        row = series(date(2027, 1, 4), occurrence_overrides={"2027-01-11": value})
        self.assertEqual(list(core.expand(row, date(2027, 1, 11), date(2027, 1, 12))), [])
        got = list(core.expand(row, date(2029, 7, 3), date(2029, 7, 6)))
        self.assertEqual([(o.occurrence_date, o.title) for o in got], [("2027-01-11", "Moved")])

    def test_exceptions_must_belong_to_the_rule(self):
        window = date(2027, 1, 1), date(2027, 2, 1)
        for day in ("2027-01-05", "2026-12-28", "20270111", "x", None):
            with self.subTest(day=day), self.assertRaises((ValueError, TypeError)):
                list(core.expand(series(date(2027, 1, 4), cancelled_dates=[day]), *window))
        many = [(date(2027, 1, 1) + timedelta(days=n)).isoformat() for n in range(core.MAX_CANCELLED + 1)]
        row = series(date(2027, 1, 1), frequency="daily", cancelled_dates=many[:-1])
        self.assertEqual(core.next_occurrence(row, date(2027, 1, 1)).occurrence_date, many[-1])
        with self.assertRaises(ValueError):
            core.next_occurrence(series(date(2027, 1, 1), frequency="daily", cancelled_dates=many), date(2027, 1, 1))


@override_settings(ALLOWED_HOSTS=["family.example.invalid", "testserver"])
class EndlessSeriesTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        User = get_user_model()
        self.a, self.b, self.c = [User.objects.create_user(username=n) for n in ("a", "b", "c")]
        self.h = Household.objects.create(name="Synthetic")
        self.ma, self.mb = [Membership.objects.create(user=u, household=self.h) for u in (self.a, self.b)]
        self.mc = Membership.objects.create(user=self.c, household=Household.objects.create(name="Other"))
        self.client.force_login(self.a)
        self.add = reverse("add", args=[self.h.pk, "event"])

    def data(self, **changes):
        return {"title": "Synthetic", "visibility": "shared", "start": "2027-01-04", "end": "2027-01-05",
                "frequency": "weekly", "series_ends": "never", **changes}

    def create(self, **changes):
        response = self.client.post(self.add, self.data(**changes))
        self.assertEqual(response.status_code, 302, response.content.decode()[:3000])
        return Event.objects.get()

    def detail(self, row, **query):
        return reverse("event_detail", args=[self.h.pk, row.pk]) + "?" + "&".join(
            f"{k}={v}" for k, v in {"from": "2027-01-04", **query}.items())

    def titles(self, member, start, **kw):
        return [o.occurrence_date for o in calendar(member, start, start + timedelta(days=7), **kw)]

    # Form

    def test_no_end_is_the_default_once_a_frequency_is_chosen(self):
        page = self.client.get(reverse("dashboard", args=[self.h.pk]) + "?section=calendar&create=event")
        self.assertContains(page, '<option value="never" selected>Kein Ende</option>', html=True)
        row = self.create(repeat_count="", repeat_until="")
        self.assertEqual((row.repeat_count, row.repeat_until, row.series_end, row.series_ends), (None, None, None, "never"))
        self.assertEqual(self.titles(self.ma, date(2099, 1, 1)), ["2099-01-05"])

    def test_single_event_is_unchanged_whatever_the_hidden_fields_hold(self):
        row = self.create(frequency="none", series_ends="until", repeat_until="1999-01-01", repeat_count="999")
        self.assertEqual((row.repeat_count, row.repeat_until, row.series_end, row.series_ends),
                         (1, None, date(2027, 1, 5), ""))

    def test_each_end_ignores_the_fields_of_the_others(self):
        row = self.create(series_ends="until", repeat_until="2027-01-25", repeat_count="999")
        self.assertEqual((row.repeat_count, row.repeat_until, row.series_end), (4, date(2027, 1, 25), date(2027, 1, 26)))
        row.delete()
        row = self.create(series_ends="count", repeat_until="kein Datum", repeat_count="3")
        self.assertEqual((row.repeat_count, row.repeat_until, row.series_ends), (3, None, "count"))
        row.delete()
        self.assertEqual(self.create(repeat_count="999", repeat_until="x").series_ends, "never")

    def test_messages_name_the_field_and_never_a_constraint(self):
        for changes, field, message in (
                ({"series_ends": "count", "repeat_count": ""}, "repeat_count", "Bitte 2 bis 100 Termine angeben"),
                ({"series_ends": "count", "repeat_count": "1"}, "repeat_count", "Bitte 2 bis 100 Termine angeben"),
                ({"series_ends": "count", "repeat_count": "101"}, "repeat_count", "100"),
                ({"series_ends": "until", "repeat_until": ""}, "repeat_until", "Bitte den letzten Tag angeben"),
                ({"series_ends": "until", "repeat_until": "2027-01-04"}, "repeat_until", "nach dem Beginn"),
                ({"series_ends": "until", "repeat_until": "2027-01-06"}, "repeat_until", "keine Wiederholung"),
                ({"series_ends": "until", "repeat_until": "2099-01-01"}, "repeat_until", "mehr als 100"),
                ({"series_ends": "later"}, "series_ends", ""),
                ({"end": "2027-01-01"}, "end", "")):
            with self.subTest(changes=changes):
                response = self.client.post(self.add, self.data(**changes))
                self.assertEqual(response.status_code, 400)
                errors = response.context["form"].errors
                self.assertEqual(list(errors), [field], errors.as_json())
                self.assertIn(message, " ".join(errors[field]))
                for constraint in Event._meta.constraints:
                    self.assertNotContains(response, constraint.name, status_code=400)
                self.assertNotContains(response, "Constraint", status_code=400)
        self.assertFalse(Event.objects.exists())

    def test_first_date_needs_a_real_time_but_later_clock_changes_do_not_matter(self):
        clock = {"start_time": "02:30", "end_time": "03:15", "zone": "Europe/Berlin"}
        self.assertEqual(self.client.post(self.add, self.data(start="2027-03-28", end="2027-03-28", **clock)).status_code, 400)
        row = self.create(start="2027-03-21", end="2027-03-21", **clock)
        self.assertEqual(self.titles(self.ma, date(2027, 3, 28)), ["2027-03-28"])
        response = self.client.post(self.detail(row, occurrence_date="2027-03-28"), {
            "action": "edit_occurrence", "revision": 1, "occurrence_date": "2027-03-28", "title": "Changed",
            "start": "2027-03-28", "end": "2027-03-28", "start_time": "03:30", "end_time": "04:15",
            "zone": "Europe/Berlin", "visibility": "shared", "frequency": "none"})
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(list(row.occurrence_overrides), ["2027-03-28"])

    def test_occurrence_in_the_repeated_hour_can_be_renamed(self):
        clock = {"start": "2027-10-24", "end": "2027-10-24", "start_time": "02:30", "zone": "Europe/Berlin"}
        auth = self.auth(self.ma, self.a, "personal_full")
        for ending in ({"end_time": "02:45"}, {"end_time": "", "open_end": "on"}):
            with self.subTest(ending=ending):
                row = self.create(**clock, **ending)
                day = "2027-10-31"
                before = core.find_occurrence(row, day)
                form = {**clock, **ending, "start": day, "end": day, "visibility": "shared", "frequency": "none"}
                edit = {"action": "edit_occurrence", "revision": 1, "occurrence_date": day, **form, "title": "Web"}
                self.assertEqual(self.client.post(self.detail(row, occurrence_date=day), edit).status_code, 302)
                call = dict(action="edit_occurrence", kind="event", item_id=str(row.pk), occurrence_date=day)
                self.assertEqual(self.call(auth, revision=2, fields={"title": "Assistant"}, **call).status_code, 200)
                row.refresh_from_db()
                after = core.find_occurrence(row, day)
                self.assertEqual((after.title, after.start_at, after.end_at), ("Assistant", before.start_at, before.end_at))
                # A newly entered ambiguous time stays forbidden.
                self.assertEqual(self.call(auth, revision=3, fields={"start_time": "02:20"}, **call).status_code, 400)
                row.delete()

    def test_edit_switches_between_all_ends_and_keeps_far_exceptions(self):
        row = self.create()
        self.assertEqual(self.client.post(self.detail(row), {"action": "cancel", "revision": 1,
                                                             "occurrence_date": "2030-01-07"}).status_code, 302)
        page = self.client.get(self.detail(row))
        self.assertContains(page, "ohne Ende")
        self.assertContains(page, '<option value="never" selected>Kein Ende</option>', html=True)
        for revision, changes, expected in (
                (2, {"title": "Renamed"}, (None, None, ["2030-01-07"])),
                (3, {"series_ends": "count", "repeat_count": "5"}, (5, None, [])),
                (4, {"series_ends": "until", "repeat_until": "2027-02-01"}, (5, date(2027, 2, 1), [])),
                (5, {}, (None, None, []))):
            response = self.client.post(self.detail(row), self.data(action="edit", revision=revision, **changes))
            self.assertEqual(response.status_code, 302)
            row.refresh_from_db()
            self.assertEqual((row.repeat_count, row.repeat_until, row.cancelled_dates), expected)
            self.assertEqual(row.series_end is None, row.repeat_count is None)

    # Occurrences, revisions, access

    def test_cancel_restore_edit_and_reset_far_in_the_future(self):
        row = self.create()
        far = "2060-01-05"
        self.assertEqual(self.titles(self.ma, date(2060, 1, 5)), [far])
        path = self.detail(row, series_from="2060-01-01")
        self.assertContains(self.client.get(path), far)
        response = self.client.post(path, {"action": "cancel", "revision": 1, "occurrence_date": far})
        self.assertIn("series_from=2060-01-01", response["Location"])
        self.assertEqual(self.titles(self.ma, date(2060, 1, 5)), [])
        self.assertEqual(self.client.post(path, {"action": "cancel", "revision": 2, "occurrence_date": far}).status_code, 400)
        self.assertEqual(self.client.post(path, {"action": "cancel", "revision": 2, "occurrence_date": "2060-01-06"}).status_code, 400)
        # Outdated revisions change nothing.
        before = Event.objects.values().get()
        self.client.post(path, {"action": "restore", "revision": 1, "occurrence_date": far})
        self.assertEqual(Event.objects.values().get(), before)
        self.assertEqual(self.client.post(path, {"action": "restore", "revision": 2, "occurrence_date": far}).status_code, 302)
        edit = {"action": "edit_occurrence", "revision": 3, "occurrence_date": far, "title": "Moved",
                "start": "2026-12-01", "end": "2026-12-02", "visibility": "shared", "frequency": "none"}
        self.assertEqual(self.client.post(path + "&occurrence_date=" + far, edit).status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.series_start, row.series_end), (date(2026, 12, 1), None))
        self.assertEqual(self.titles(self.ma, date(2026, 12, 1)), [far])
        self.assertEqual(self.titles(self.ma, date(2060, 1, 5)), [])
        self.assertEqual(self.client.post(path, {"action": "reset_occurrence", "revision": 4, "occurrence_date": far}).status_code, 302)
        self.assertEqual(self.titles(self.ma, date(2060, 1, 5)), [far])

    def test_exception_limits_are_explained(self):
        row = self.create(frequency="daily")
        days = [(row.start + timedelta(days=n)).isoformat() for n in range(core.MAX_CANCELLED + 1)]
        Event.objects.update(cancelled_dates=days[:-1])
        response = self.client.post(self.detail(row), {"action": "cancel", "revision": 1, "occurrence_date": days[-1]})
        self.assertContains(response, "Höchstens 1000 ausgelassene Termine", status_code=400)

    def test_detail_page_is_paged_and_bounded(self):
        for frequency, most in (("daily", 14), ("weekly", 13), ("monthly", 13), ("yearly", 11)):
            row = self.create(frequency=frequency)
            for position in ("", "1800-01-01", "2060-06-01", "9999-12-31", "x"):
                with self.subTest(frequency=frequency, position=position):
                    page = self.client.get(self.detail(row, series_from=position))
                    self.assertEqual(page.status_code, 200)
                    self.assertLessEqual(len(page.context["occurrences"]), most)
                    self.assertTrue(page.context["occurrences"])
            row.delete()

    def test_detail_page_opens_at_the_calendar_period(self):
        row = self.create()
        path = reverse("event_detail", args=[self.h.pk, row.pk])
        self.assertEqual(self.client.get(path + "?from=2040-01-02").context["occurrences"][0].occurrence_date, "2040-01-02")
        page = self.client.get(path + "?from=2040-01-02&series_from=2050-01-03")
        self.assertEqual(page.context["occurrences"][0].occurrence_date, "2050-01-03")

    def test_visibility_and_household_boundaries(self):
        row = self.create(visibility="private")
        far = date(2050, 1, 3)
        self.assertEqual(len(self.titles(self.ma, far)), 1)
        self.assertEqual(self.titles(self.ma, far, shared_only=True), [])
        for user, member in ((self.b, self.mb), (self.c, self.mc)):
            self.assertEqual(self.titles(member, far), [])
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.detail(row)).status_code, 404)
        Event.objects.update(visibility="shared")
        self.assertEqual(len(self.titles(self.mb, far)), 1)
        self.assertEqual(self.titles(self.mc, far), [])
        self.client.force_login(self.b)
        page = self.client.get(self.detail(row, series_from="2050-01-01"))
        self.assertContains(page, "ohne Ende")
        self.assertContains(page, "series_from=")
        self.assertNotContains(page, 'name="revision"')
        self.assertEqual(self.client.post(self.detail(row), {"action": "cancel", "revision": 1,
                                                             "occurrence_date": "2050-01-03"}).status_code, 404)

    # Projections

    def test_reminders_replies_and_briefing_far_from_the_start(self):
        row = self.create(start="2027-03-21", end="2027-03-21", start_time="02:30", end_time="03:15", zone="Europe/Berlin")
        day = datetime(2027, 3, 28, tzinfo=timezone.utc)
        self.assertEqual([at.isoformat() for at, _, _ in targets(row, day.date(), day.date() + timedelta(days=1))],
                         ["2027-03-28T01:30:00+00:00"])
        later = core.local_instant(date(2045, 6, 4), time(2, 30), core.HOUSEHOLD_ZONE)
        self.assertEqual(date(2045, 6, 4).weekday(), row.start.weekday())
        self.assertTrue(claim(self.mb.pk, later - timedelta(hours=1)))
        self.assertFalse(claim(self.mb.pk, later - timedelta(hours=1) + timedelta(days=1)))
        self.assertFalse(claim(self.mc.pk, later - timedelta(hours=1)))
        self.assertIn("1 Termine", build_briefing(self.mb, "morning", today=date(2045, 6, 4))["body"])
        EventInfo.objects.create(event=row, reply="open", reply_due=date(2045, 6, 1))
        self.assertEqual(list(reply_deadlines(self.ma, date(2045, 6, 1))), [row])

    def test_window_export_round_trip_does_not_duplicate(self):
        self.create()
        path = reverse("calendar_export", args=[self.h.pk]) + "?from=2050-01-03&days=7"
        raw = self.client.get(path)
        self.assertEqual(raw.status_code, 200)
        entries = Calendar.from_ical(raw.content).walk("VEVENT")
        self.assertEqual(len(entries), 1)
        self.assertNotIn("RRULE", entries[0])
        from .ical_import import import_events
        from .ical_source import parse_calendar
        import_events(self.ma, parse_calendar(raw.content, "shared"), "shared")
        self.assertEqual(Event.objects.count(), 1)

    def test_caldav_projects_a_bounded_window_that_moves_monthly(self):
        daily = self.create(frequency="daily", start="2020-01-01", end="2020-01-02")
        first, last = core.projection_window(daily, date(2027, 5, 1))
        self.assertEqual(core.projection_window(daily, date(2027, 5, 31)), (first, last))
        self.assertNotEqual(core.projection_window(daily, date(2027, 6, 1)), (first, last))
        self.assertLess(len(list(core.expand(daily, first, last))), 5000 / 6)
        self.assertEqual(core.projection_window(SimpleNamespace(repeat_count=3), date(2027, 5, 1)), ())

    # Machine access

    def auth(self, member, user, scope):
        login, secret = issue_device(user, member.pk, scope, scope=scope)
        return "Basic " + b64encode(f"{login}:{secret}".encode()).decode()

    def call(self, auth, **raw):
        response = self.client_class().post(reverse("calendar_assistant"), json.dumps({"operation_id": str(uuid4()), **raw}),
                                            content_type="application/json", secure=True, HTTP_AUTHORIZATION=auth)
        return response

    def test_widget_snapshot_contains_only_the_window(self):
        self.create()
        response = self.client_class().get(reverse("widget_snapshot"), {"from": "2070-01-01", "days": "7"}, secure=True,
                                           HTTP_AUTHORIZATION=self.auth(self.mb, self.b, "widget"))
        self.assertEqual([e["occurrence_date"] for e in response.json()["events"]["items"]], ["2070-01-06"])

    def test_assistant_creates_reads_and_edits_every_end(self):
        auth = self.auth(self.ma, self.a, "personal_full")
        base = {"title": "Synthetic", "start": "2027-01-04", "end": "2027-01-05", "frequency": "weekly"}

        def create(**fields):
            return self.call(auth, action="create", kind="event", visibility="private", fields={**base, **fields})
        for fields in ({"series_ends": "never", "repeat_count": 3}, {"series_ends": "until"}, {"series_ends": "count"},
                       {"series_ends": "until", "repeat_count": 3}, {"series_ends": "x"},
                       {"series_ends": "never", "frequency": "none"}, {"repeat_count": 3, "repeat_until": "2027-02-01"},
                       {"repeat_count": 101}, {"frequency": "none", "repeat_count": 3}):
            with self.subTest(fields=fields):
                self.assertEqual(create(**fields).status_code, 400)
        self.assertFalse(Event.objects.exists())
        for fields, expected in (({}, ("never", None, None)), ({"series_ends": "never"}, ("never", None, None)),
                                 ({"repeat_count": 3}, ("count", 3, None)),
                                 ({"repeat_until": "2027-01-18"}, ("until", 3, "2027-01-18")),
                                 ({"series_ends": "until", "repeat_until": "2027-01-18"}, ("until", 3, "2027-01-18"))):
            with self.subTest(fields=fields):
                response = create(**fields)
                self.assertEqual(response.status_code, 200, response.content)
                row = Event.objects.get(pk=response.json()["event"]["id"])
                self.assertEqual((row.series_ends, row.repeat_count, row.repeat_until and row.repeat_until.isoformat()), expected)
                # A partial update keeps the chosen end.
                change = self.call(auth, action="update", kind="event", item_id=str(row.pk), revision=1, fields={"title": "New"})
                self.assertEqual(change.status_code, 200, change.content)
                row.refresh_from_db()
                self.assertEqual((row.title, row.series_ends, row.repeat_count), ("New", *expected[:2]))
                stale = self.call(auth, action="update", kind="event", item_id=str(row.pk), revision=1, fields={"title": "Old"})
                self.assertEqual(stale.status_code, 409)
                row.delete()

    def test_assistant_edits_one_far_occurrence(self):
        auth = self.auth(self.ma, self.a, "personal_full")
        row = self.create()
        call = dict(kind="event", item_id=str(row.pk), occurrence_date="2050-01-03")
        self.assertEqual(self.call(auth, action="edit_occurrence", revision=1, fields={"series_ends": "never"}, **call).status_code, 400)
        self.assertEqual(self.call(auth, action="edit_occurrence", revision=1, fields={"title": "Once"}, **call).status_code, 200)
        self.assertEqual(self.call(auth, action="cancel", revision=2, **{**call, "occurrence_date": "2050-01-10"}).status_code, 200)
        row.refresh_from_db()
        self.assertEqual((row.series_ends, list(row.occurrence_overrides), row.cancelled_dates),
                         ("never", ["2050-01-03"], ["2050-01-10"]))

    # Storage

    def test_database_rejects_half_defined_series(self):
        base = dict(owner=self.ma, title="Synthetic", start=date(2027, 1, 4), end=date(2027, 1, 5), series_start=date(2027, 1, 4))
        finite = {**base, "series_end": date(2027, 2, 1)}
        for values in ({**finite, "frequency": "none", "repeat_count": None},
                       {**base, "frequency": "none", "repeat_count": None, "series_end": None},
                       {**finite, "frequency": "weekly", "repeat_count": None},
                       {**base, "frequency": "weekly", "repeat_count": 3, "series_end": None},
                       {**finite, "frequency": "weekly", "repeat_count": 101},
                       {**finite, "frequency": "weekly", "repeat_count": 1},
                       {**finite, "frequency": "none", "repeat_count": 1, "repeat_until": date(2027, 2, 1)},
                       {**base, "frequency": "weekly", "repeat_count": None, "series_end": None, "repeat_until": date(2027, 2, 1)}):
            with self.subTest(values=values), self.assertRaises(IntegrityError), transaction.atomic():
                Event.objects.bulk_create([Event(**values)])

    def test_many_endless_series_stay_cheap(self):
        start = date(1990, 1, 1)
        for n in range(200):
            Event.objects.create(owner=self.ma, title=f"Synthetic {n}", start=start + timedelta(days=n),
                                 end=start + timedelta(days=n + 1), frequency="weekly", repeat_count=None)
        with self.assertNumQueries(1):
            result = calendar(self.ma, date(2080, 1, 1), date(2080, 1, 8))
        self.assertEqual(len(result), 200)
