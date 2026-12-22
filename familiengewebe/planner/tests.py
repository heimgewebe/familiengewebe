from datetime import date
from uuid import uuid4
from django.contrib.auth import get_user_model
from django.test import TestCase, Client, TransactionTestCase
from django.conf import settings
from django.db import connection, connections, transaction
from threading import Thread
from queue import Queue
from time import monotonic, sleep
from unittest import skipUnless
from unittest.mock import patch
from django.urls import reverse
from .models import Household, Membership, Event, Task, CreationReceipt


class PlannerClient(Client):
    def get(self, *args, **kwargs):
        kwargs.setdefault("secure", settings.SECURE_SSL_REDIRECT)
        return super().get(*args, **kwargs)

    def post(self, path, data=None, *args, **kwargs):
        if "/add/" in path and isinstance(data, dict):
            data = dict(data)
            data.setdefault("operation_id", str(uuid4()))
        kwargs.setdefault("secure", settings.SECURE_SSL_REDIRECT)
        if settings.SECURE_SSL_REDIRECT:
            kwargs.setdefault("HTTP_REFERER", "https://testserver/")
        return super().post(path, data, *args, **kwargs)


class HouseholdTests(TestCase):
    client_class = PlannerClient
    def setUp(self):
        User = get_user_model()
        self.a, self.b, self.c = [User.objects.create_user(username=n) for n in ("a", "b", "c")]
        self.h = Household.objects.create(name="Test household")
        self.other = Household.objects.create(name="Other household")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.mc = Membership.objects.create(user=self.c, household=self.other)
        self.client.force_login(self.a)
        self.home = reverse("dashboard", args=[self.h.pk])
        self.snap = reverse("snapshot", args=[self.h.pk]) + "?from=2027-01-01"
        self.add = lambda kind: reverse("add", args=[self.h.pk, kind])
        self.mark = lambda kind, row: reverse("mark", args=[self.h.pk, kind, row.pk])

    def test_create_and_visibility(self):
        for vis in ("shared", "private"):
            r = self.client.post(self.add("event"), {"title": vis+" event", "visibility": vis,
                "start": "2027-01-02", "end": "2027-01-03"})
            self.assertEqual(r.status_code, 302)
            self.assertEqual(self.client.post(self.add("task"), {"title": vis+" task", "visibility": vis}).status_code, 302)
            self.assertEqual(self.client.post(self.add("shopping"), {"title": vis+" milk", "visibility": vis, "quantity": "2"}).status_code, 302)
        page = self.client.get(self.home+"?from=2027-01-01")
        self.assertContains(page, "private event")
        self.assertContains(page, "private task")
        self.assertContains(page, "private milk")
        self.client.force_login(self.b)
        page = self.client.get(self.home+"?from=2027-01-01")
        for kind in ("event", "task", "milk"):
            self.assertContains(page, "shared "+kind)
            self.assertNotContains(page, "private "+kind)
        self.client.force_login(self.a)
        result = self.client.get(self.snap)
        self.assertEqual(result.status_code, 200)
        for group in ("events", "tasks", "shopping"):
            self.assertEqual(len(result.json()[group]["items"]), 1)
        self.assertNotContains(result, "private")
        self.assertEqual(result["Cache-Control"], "no-store")

    def test_cross_household_and_inactive(self):
        self.client.force_login(self.c)
        self.assertEqual(self.client.get(self.home).status_code, 404)
        self.assertEqual(self.client.get(self.snap).status_code, 404)
        self.assertEqual(self.client.post(self.add("task"), {"title":"Wrong","visibility":"shared"}).status_code, 404)
        self.client.force_login(self.b)
        self.mb.active = False
        self.mb.save()
        self.assertEqual(self.client.get(self.home).status_code, 404)

    def test_completion_cas_and_private_denial(self):
        shared = Task.objects.create(owner=self.ma, title="Shared")
        private = Task.objects.create(owner=self.ma, title="Private", visibility="private")
        other = Task.objects.create(owner=self.mc, title="Other")
        self.client.force_login(self.b)
        for row in (private, other):
            self.assertEqual(self.client.post(self.mark("task", row), {"revision":1,"done":"true"}).status_code, 404)
        self.assertEqual(self.client.post(self.mark("task", shared), {"revision":1,"done":"true"}).status_code, 302)
        stale = self.client.post(self.mark("task", shared), {"revision":1,"done":"false"})
        self.assertTrue(stale.url.endswith("&notice=changed"))
        shared.refresh_from_db()
        self.assertTrue(shared.done)
        self.assertEqual(shared.revision, 2)

    def test_calendar_overlap_and_validation(self):
        for title, start, end in [("Spans", date(2026,12,30), date(2027,1,2)),
                ("Outside",date(2027,1,8),date(2027,1,9))]:
            Event.objects.create(owner=self.ma, title=title,start=start,end=end)
        self.assertEqual([x["title"] for x in self.client.get(self.snap).json()["events"]["items"]], ["Spans"])
        self.assertEqual(self.client.post(self.add("event"), {"title":"Invalid","visibility":"shared",
            "start":"2027-01-03","end":"2027-01-03"}).status_code, 400)
        self.assertEqual(self.client.get(self.home+"?from=bad").status_code, 400)

    def test_invalid_stored_series_isolated_and_owner_can_remove(self):
        from datetime import datetime, timezone
        from icalendar import Calendar
        # The first occurrence is valid; the second falls in the Berlin DST gap.
        broken = Event.objects.create(owner=self.ma, title="Broken shared",
            start=date(2027,3,21), end=date(2027,3,21), frequency="weekly", repeat_count=2,
            start_at=datetime(2027,3,21,1,30,tzinfo=timezone.utc),
            end_at=datetime(2027,3,21,2,30,tzinfo=timezone.utc), zone="Europe/Berlin")
        private = Event.objects.create(owner=self.ma, title="Hidden broken", visibility="private",
            start=date(2027,3,21), end=date(2027,3,21),
            start_at=datetime(2027,3,21,1,30,tzinfo=timezone.utc),
            end_at=datetime(2027,3,21,2,30,tzinfo=timezone.utc), zone="Europe/Berlin")
        Event.objects.filter(pk=private.pk).update(zone="Invalid/Zone")
        Event.objects.create(owner=self.ma, title="Healthy", start=date(2027,3,22), end=date(2027,3,23))
        window = "?from=2027-03-21"
        snapshot = reverse("snapshot", args=[self.h.pk])+window
        export = reverse("calendar_export", args=[self.h.pk])+window
        detail = reverse("event_detail", args=[self.h.pk,broken.pk])+window
        private_detail = reverse("event_detail", args=[self.h.pk,private.pk])+window
        page = self.client.get(self.home+window)
        self.assertContains(page,"2 ungültige Termine")
        self.assertContains(page,"Healthy")
        self.assertContains(page,"Broken shared korrigieren oder entfernen")
        self.assertContains(page,"Hidden broken korrigieren oder entfernen")
        self.client.force_login(self.b)
        page = self.client.get(self.home+window)
        self.assertContains(page,"1 ungültige Termine")
        self.assertContains(page,"Healthy")
        self.assertNotContains(page,"Hidden broken")
        self.assertNotContains(page,"Broken shared")
        self.assertEqual(self.client.get(detail).status_code,404)
        self.assertEqual(self.client.get(private_detail).status_code,404)
        events = self.client.get(snapshot).json()["events"]
        self.assertEqual([x["title"] for x in events["items"]],["Healthy"])
        self.assertEqual(events["invalid_count"],1)
        self.assertTrue(events["truncated"])
        self.assertEqual(self.client.get(export).status_code,409)
        self.client.force_login(self.a)
        self.assertContains(self.client.get(detail),"Dieser Termin ist ungültig")
        self.assertContains(self.client.get(private_detail),"Entfernen")
        self.assertEqual(self.client.post(detail,{"action":"cancel","revision":1,
            "occurrence_date":"2027-03-21"}).status_code,400)
        self.assertEqual(self.client.post(detail,{"action":"remove","revision":1,"confirm":"yes"}).status_code,302)
        response = self.client.get(export)
        self.assertEqual(response.status_code,200)
        self.assertEqual([str(e["SUMMARY"]) for e in Calendar.from_ical(response.content).walk("VEVENT")],["Healthy"])
        self.assertEqual(self.client.get(export+"&scope=visible").status_code,409)
        self.assertEqual(self.client.post(private_detail,{"action":"remove","revision":1,"confirm":"yes"}).status_code,302)
        self.assertEqual(self.client.get(export+"&scope=visible").status_code,200)
        self.assertEqual(self.client.get(snapshot).json()["events"]["invalid_count"],0)

    def test_production_static_root_must_be_explicit_and_absolute(self):
        import runpy
        from pathlib import Path
        from unittest.mock import patch
        from django.core.exceptions import ImproperlyConfigured
        settings_path = Path(__file__).with_name("settings.py")
        env = {"FAMILIENGEWEBE_SECRET_KEY":"synthetic-"+"x"*60,
               "FAMILIENGEWEBE_HOSTS":"testserver","PGDATABASE":"synthetic",
               "PGUSER":"synthetic","PGHOST":"/nonexistent-synthetic-socket"}
        for value in (None,"relative/static"):
            config = dict(env)
            if value is not None:
                config["FAMILIENGEWEBE_STATIC_ROOT"] = value
            with self.subTest(value=value), patch.dict("os.environ",config,clear=True):
                with self.assertRaisesRegex(ImproperlyConfigured,"static root"):
                    runpy.run_path(str(settings_path))
        with patch.dict("os.environ",{**env,"FAMILIENGEWEBE_STATIC_ROOT":"/srv/family/static"},clear=True):
            self.assertEqual(runpy.run_path(str(settings_path))["STATIC_ROOT"],"/srv/family/static")

    def test_auth_csrf_and_no_actor_override(self):
        anon = PlannerClient()
        self.assertEqual(anon.get(self.snap).status_code,302)
        secure = PlannerClient(enforce_csrf_checks=True)
        secure.force_login(self.a)
        data = {"title":"Not allowed", "visibility":"shared","owner":self.mc.pk}
        self.assertEqual(secure.post(self.add("task"),data).status_code,403)
        secure.get(self.home)
        data["csrfmiddlewaretoken"] = secure.cookies["csrftoken"].value
        self.assertEqual(secure.post(self.add("task"),data).status_code,302)
        self.assertEqual(Task.objects.get().owner,self.ma)
        self.assertEqual(self.client.get(self.add("task")).status_code,405)

    def test_https_transport_policy(self):
        if settings.SECURE_SSL_REDIRECT:
            raw = Client()
            self.assertEqual(raw.get("/login/").status_code, 301)
            self.assertEqual(raw.get("/login/", secure=True).status_code, 200)
            self.assertTrue(raw.cookies["csrftoken"]["secure"])
            self.assertTrue(settings.SESSION_COOKIE_SECURE)
        else:
            self.assertFalse(settings.SESSION_COOKIE_SECURE)

    def event_data(self, **changes):
        return dict({"title": "Timed marker", "visibility": "shared",
                     "start": "2027-03-21", "end": "2027-03-21",
                     "start_time": "10:00", "end_time": "11:00",
                     "zone": "Europe/Berlin"}, **changes)

    def test_timed_series_preserves_local_time_across_dst(self):
        result = self.client.post(self.add("event"), self.event_data(frequency="weekly", repeat_count=3))
        self.assertEqual(result.status_code, 302)
        event = Event.objects.get()
        self.assertEqual(event.start_at.isoformat(), "2027-03-21T09:00:00+00:00")
        path = reverse("snapshot", args=[self.h.pk])
        first = self.client.get(path+"?from=2027-03-21").json()["events"]["items"][0]
        second = self.client.get(path+"?from=2027-03-28").json()["events"]["items"][0]
        self.assertEqual(first["start_at"], "2027-03-21T09:00:00Z")
        self.assertEqual(second["start_at"], "2027-03-28T08:00:00Z")
        self.assertEqual(first["event_id"], second["event_id"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertFalse(second["all_day"])
        self.assertContains(self.client.get(self.home+"?from=2027-03-28"), "10:00")
        self.assertEqual(self.client.get(path+"?from=2027-04-11").json()["events"]["items"], [])

    def test_reject_dst_gap_fold_invalid_zone_and_future_series_gap(self):
        for changes in [
            {"start": "2027-03-28", "end": "2027-03-28", "start_time": "02:30", "end_time": "03:30"},
            {"start": "2027-10-31", "end": "2027-10-31", "start_time": "02:30", "end_time": "03:30"},
            {"zone": "Not/AZone"},
            {"end_time": ""},
            {"end_time": "09:00"},
            {"start_time": "02:30", "end_time": "03:30", "frequency": "weekly", "repeat_count": 2},
            {"frequency": "weekly", "repeat_count": 101},
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.client.post(self.add("event"), self.event_data(**changes)).status_code, 400)
        self.assertFalse(Event.objects.exists())

    def test_series_end_date_sets_inclusive_occurrence_count(self):
        result = self.client.post(self.add("event"), self.event_data(frequency="weekly", repeat_until="2027-04-11"))
        self.assertEqual(result.status_code, 302)
        self.assertEqual(Event.objects.get().repeat_count, 4)  # 21.3., 28.3., 4.4., 11.4.

    def test_series_end_date_rejects_conflicts_and_overflow(self):
        for changes in [
            {"repeat_until": "2027-04-11"},  # no frequency
            {"frequency": "weekly", "repeat_count": 3, "repeat_until": "2027-04-11"},
            {"frequency": "weekly", "repeat_until": "2027-03-21"},
            {"frequency": "daily", "repeat_until": "2027-12-31"},  # more than 100
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.client.post(self.add("event"), self.event_data(**changes)).status_code, 400)
        self.assertFalse(Event.objects.exists())

    def test_foreign_zone_and_midnight_boundary(self):
        self.assertEqual(self.client.post(self.add("event"), self.event_data(
            start="2027-01-01", end="2027-01-02", start_time="23:30", end_time="00:00",
            zone="America/New_York")).status_code, 302)
        path = reverse("snapshot", args=[self.h.pk])
        result = self.client.get(path+"?from=2027-01-02").json()["events"]["items"][0]
        self.assertEqual(result["start"], "2027-01-02")
        self.assertEqual(result["end"], "2027-01-03")
        self.assertEqual(result["start_at"], "2027-01-02T04:30:00Z")
        self.assertEqual(self.client.post(self.add("event"), self.event_data(
            title="Midnight", start="2027-01-03", end="2027-01-04", start_time="23:00", end_time="00:00")).status_code, 302)
        rows = self.client.get(path+"?from=2027-01-04").json()["events"]["items"]
        self.assertEqual(rows, [])

    def test_monthly_series_and_cancel_edit_remove_owner_only(self):
        self.assertEqual(self.client.post(self.add("event"), self.event_data(
            start="2027-01-31", end="2027-02-01", start_time="", end_time="",
            frequency="monthly", repeat_count=3)).status_code, 302)
        event = Event.objects.get()
        detail = reverse("event_detail", args=[self.h.pk, event.pk])
        path = reverse("snapshot", args=[self.h.pk])
        self.assertContains(self.client.get(detail), "2027-03-31")
        self.assertContains(self.client.get(detail), "2027-05-31")
        self.assertEqual(self.client.get(path+"?from=2027-02-21").json()["events"]["items"], [])
        self.client.force_login(self.b)
        # Household members may read a shared event, never edit it.
        page = self.client.get(detail)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Termin bearbeiten")
        self.assertNotContains(page, 'name="action"')
        self.assertEqual(self.client.post(detail, {"action":"remove","revision":1,"confirm":"yes"}).status_code,404)
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(detail, {"action":"cancel","revision":1,"occurrence_date":"2027-03-31"}).status_code,302)
        self.assertEqual(self.client.get(path+"?from=2027-03-28").json()["events"]["items"], [])
        self.assertEqual(self.client.post(detail, {"action":"cancel","revision":1,"occurrence_date":"2027-05-31"}).status_code,409)
        self.assertEqual(self.client.post(detail, self.event_data(
            action="edit", revision=2, title="Edited", start="2027-01-31", end="2027-02-01",
            start_time="", end_time="", frequency="monthly", repeat_count=3)).status_code,302)
        event.refresh_from_db()
        self.assertEqual(event.title, "Edited")
        self.assertEqual(event.cancelled_dates, ["2027-03-31"])
        self.assertEqual(self.client.post(detail, {"action":"remove","revision":3}).status_code,400)
        self.assertEqual(self.client.post(detail, {"action":"remove","revision":3,"confirm":"yes"}).status_code,302)
        event.refresh_from_db()
        self.assertTrue(event.removed)
        self.assertEqual(self.client.get(path+"?from=2027-01-30").json()["events"]["items"], [])

    def test_private_recurring_event_never_in_shared_snapshot(self):
        self.assertEqual(self.client.post(self.add("event"), self.event_data(
            visibility="private", frequency="weekly", repeat_count=3)).status_code,302)
        path = reverse("snapshot", args=[self.h.pk])+"?from=2027-03-28"
        self.assertEqual(self.client.get(path).json()["events"]["items"], [])
        self.assertContains(self.client.get(self.home+"?from=2027-03-28"), "Timed marker")
        self.client.force_login(self.b)
        self.assertNotContains(self.client.get(self.home+"?from=2027-03-28"), "Timed marker")

    def test_calendar_views_and_shared_snapshot_windows(self):
        for title, begin, finish in [("First", "10:00", "11:00"),
                                     ("Overlap", "10:30", "11:30"),
                                     ("Adjacent", "11:30", "12:00")]:
            self.assertEqual(self.client.post(self.add("event"), self.event_data(
                title=title, start_time=begin, end_time=finish)).status_code,302)
        day = self.client.get(self.home+"?view=day&from=2027-03-21")
        self.assertContains(day, "Unser Tag")
        self.assertContains(day, "Zeitüberschneidung", count=2)
        month = self.client.get(self.home+"?view=month&from=2027-03-21")
        self.assertContains(month, "Unser Monat")
        self.assertEqual(len(month.context["days"]),31)
        self.assertEqual(month.context["previous"],date(2027,2,1))
        self.assertEqual(month.context["next"],date(2027,4,1))
        path = reverse("snapshot", args=[self.h.pk])
        self.assertEqual(len(self.client.get(path+"?from=2027-03-21&days=1").json()["events"]["items"]),3)
        self.assertEqual(self.client.get(path+"?from=2027-03-20&days=1").json()["events"]["items"],[])
        self.assertEqual(self.client.get(path+"?days=999").status_code,400)

    @patch("familiengewebe.planner.views.timezone.localdate", return_value=date(2026, 12, 5))
    def test_calendar_today_anchor_and_view_switches(self, _localdate):
        today = date(2026, 12, 5)
        url = self.home + "?section=calendar"
        week = self.client.get(url)
        self.assertEqual(week.context["start"], today)
        self.assertEqual(week.context["end"], date(2026, 12, 12))
        self.assertEqual(week.context["days"][0][0], today)
        self.assertContains(week, 'view=day&amp;from=2026-12-05')
        self.assertContains(week, 'view=month&amp;from=2026-12-05')
        self.assertEqual(week.context["forms"]["event"].initial["start"], today)
        month = self.client.get(url + "&view=month")
        self.assertEqual(month.context["start"], date(2026, 12, 1))
        self.assertEqual(month.context["calendar_focus"], today)
        self.assertContains(month, 'view=week&amp;from=2026-12-05')
        self.assertContains(month, 'view=day&amp;from=2026-12-05')
        past = self.client.get(url + "&view=week&from=2026-11-20")
        self.assertEqual(past.context["start"], date(2026, 11, 20))
        self.assertEqual(past.context["calendar_focus"], date(2026, 11, 20))
        self.assertContains(past, 'view=day&amp;from=2026-11-20')
        self.assertEqual(self.client.get(self.home).context["start"], date(2026, 11, 30))
        self.assertEqual(self.client.get(self.home + "?section=today").context["start"], today)

    def test_post_preserves_selected_calendar_view(self):
        query = "?view=month&from=2027-01-01"
        response = self.client.post(self.add("event")+query, self.event_data(
            start="2027-01-02", end="2027-01-02"))
        self.assertEqual(response.status_code,302)
        self.assertEqual(response.url, self.home+query)
        self.assertContains(self.client.get(response.url), "Timed marker")
        invalid = self.client.post(self.add("event")+query, self.event_data(
            start="2027-01-02", end="2027-01-02", end_time="09:00"))
        self.assertEqual(invalid.status_code,400)
        self.assertEqual(invalid.context["start"],date(2027,1,1))
        self.assertEqual(invalid.context["mode"],"month")
        task = Task.objects.create(owner=self.ma,title="Task")
        response = self.client.post(self.mark("task",task)+query,{"revision":1,"done":"true"})
        self.assertEqual(response.url,self.home+query)
        detail = reverse("event_detail",args=[self.h.pk,Event.objects.get().pk])
        response = self.client.post(detail+query,{"action":"remove","revision":1,"confirm":"yes"})
        self.assertEqual(response.url,self.home+query)
        count = Event.objects.count()
        self.assertEqual(self.client.post(self.add("event")+"?view=wrong",self.event_data()).status_code,400)
        self.assertEqual(Event.objects.count(),count)

    def test_series_reconcile_and_restore_cancelled_occurrences(self):
        self.assertEqual(self.client.post(self.add("event"), self.event_data(frequency="weekly",repeat_count=3)).status_code,302)
        event = Event.objects.get()
        detail = reverse("event_detail",args=[self.h.pk,event.pk])
        for revision, day in [(1,"2027-03-28"),(2,"2027-04-04")]:
            self.assertEqual(self.client.post(detail,{"action":"cancel","revision":revision,"occurrence_date":day}).status_code,302)
        self.assertContains(self.client.get(detail),"Wiederherstellen",count=2)
        self.assertEqual(self.client.post(detail,self.event_data(action="edit",revision=3,frequency="weekly",repeat_count=2)).status_code,302)
        event.refresh_from_db()
        self.assertEqual(event.cancelled_dates,["2027-03-28"])
        self.assertEqual(self.client.post(detail,{"action":"restore","revision":3,"occurrence_date":"2027-03-28"}).status_code,409)
        self.assertEqual(self.client.post(detail,{"action":"restore","revision":4,"occurrence_date":"2027-03-28"}).status_code,302)
        event.refresh_from_db()
        self.assertEqual(event.cancelled_dates,[])
        path=reverse("snapshot",args=[self.h.pk])+"?from=2027-03-28"
        self.assertEqual(len(self.client.get(path).json()["events"]["items"]),1)

    def test_finished_series_do_not_exhaust_candidate_limit(self):
        from icalendar import Calendar
        Event.objects.bulk_create([
            Event(owner=self.ma, title=f"Past {i}", visibility="shared",
                  start=date(2020,1,1), end=date(2020,1,2), frequency="weekly",
                  repeat_count=2, series_end=date(2020,1,9))
            for i in range(1001)
        ])
        Event.objects.create(owner=self.ma,title="Current",start=date(2027,1,2),
                             end=date(2027,1,3))
        self.assertContains(self.client.get(self.home+"?from=2027-01-01"),"Current")
        self.assertEqual([x["title"] for x in self.client.get(self.snap).json()["events"]["items"]],["Current"])
        export = self.client.get(reverse("calendar_export",args=[self.h.pk])+"?from=2027-01-01")
        self.assertEqual(export.status_code,200)
        self.assertEqual([str(e["SUMMARY"]) for e in Calendar.from_ical(export.content).walk("VEVENT")],["Current"])
        self.assertEqual(Event.objects.count(),1002)
        self.assertEqual(self.client.get(reverse("snapshot",args=[self.h.pk])+"?from=2020-01-01").status_code,400)

    def test_series_end_updated_with_revision(self):
        self.assertEqual(self.client.post(self.add("event"),self.event_data(frequency="weekly",repeat_count=3)).status_code,302)
        event=Event.objects.get()
        self.assertEqual(event.series_end,date(2027,4,4))
        detail=reverse("event_detail",args=[self.h.pk,event.pk])
        self.assertEqual(self.client.post(detail,self.event_data(action="edit",revision=1,frequency="weekly",repeat_count=2)).status_code,302)
        event.refresh_from_db()
        self.assertEqual(event.series_end,date(2027,3,28))
        self.assertEqual(self.client.post(detail,self.event_data(action="edit",revision=1,frequency="weekly",repeat_count=5)).status_code,409)
        event.refresh_from_db()
        self.assertEqual(event.series_end,date(2027,3,28))

    def test_extreme_dates_reject_without_server_error(self):
        self.assertEqual(self.client.post(self.add("event"),self.event_data(
            start="0001-01-01",end="0001-01-01",start_time="00:00",end_time="01:00")).status_code,400)
        self.assertEqual(self.client.post(self.add("event")+"?view=day&from=0001-01-01",
            self.event_data(end_time="09:00")).status_code,400)
        self.assertFalse(Event.objects.exists())

    def test_create_idempotency_scope_conflict_and_missing_operation(self):
        op = str(uuid4())
        payload = {"title":"Idempotent task", "visibility":"shared", "operation_id":op}
        self.assertEqual(self.client.post(self.add("task"), payload).status_code,302)
        self.assertEqual(self.client.post(self.add("task"), payload).status_code,302)
        self.assertEqual(Task.objects.count(),1)
        self.assertEqual(CreationReceipt.objects.count(),1)
        self.assertEqual(self.client.post(self.add("task"), dict(payload,title="Changed")).status_code,409)
        self.assertEqual(self.client.post(self.add("shopping"), payload).status_code,409)
        self.assertEqual(self.client.post(self.add("task"), dict(payload,operation_id="")).status_code,400)
        self.assertEqual(Task.objects.count(),1)
        self.client.force_login(self.b)
        self.assertEqual(self.client.post(self.add("task"),payload).status_code,302)
        self.assertEqual(Task.objects.count(),2)
        self.assertEqual(CreationReceipt.objects.count(),2)

    def test_create_retry_after_removal_does_not_resurrect(self):
        payload = self.event_data(operation_id=str(uuid4()))
        self.assertEqual(self.client.post(self.add("event"),payload).status_code,302)
        event=Event.objects.get()
        detail=reverse("event_detail",args=[self.h.pk,event.pk])
        self.assertEqual(self.client.post(detail,{"action":"remove","revision":1,"confirm":"yes"}).status_code,302)
        self.assertEqual(self.client.post(self.add("event"),payload).status_code,302)
        self.assertEqual(Event.objects.count(),1)
        event.refresh_from_db()
        self.assertTrue(event.removed)

    def test_creation_receipt_rollback_and_form_operation_id(self):
        from unittest.mock import patch
        from .forms import TaskForm
        from .services import create_entry
        from django.db import IntegrityError
        page = self.client.get(self.home)
        self.assertContains(page, 'name="operation_id"', count=3)
        form = page.context["forms"]["task"]
        op = form["operation_id"].value()
        self.assertIsNotNone(op)
        payload = {"title":"Rollback task","visibility":"shared","operation_id":str(op)}
        bound = TaskForm(payload)
        self.assertTrue(bound.is_valid())
        with patch.object(Task, "save", side_effect=IntegrityError("synthetic failure")):
            with self.assertRaises(IntegrityError):
                create_entry(self.ma,bound)
        self.assertFalse(CreationReceipt.objects.exists())
        self.assertFalse(Task.objects.exists())
        self.assertEqual(self.client.post(self.add("task"),payload).status_code,302)
        self.assertEqual(Task.objects.count(),1)
        self.assertEqual(CreationReceipt.objects.count(),1)

    def test_ics_export_visibility_utc_dates_escaping_and_stable_uid(self):
        from icalendar import Calendar
        from datetime import datetime, timezone
        shared = self.event_data(title="Familie, Einkauf; Prüfung",frequency="weekly",repeat_count=3)
        self.assertEqual(self.client.post(self.add("event"),shared).status_code,302)
        event=Event.objects.get()
        detail=reverse("event_detail",args=[self.h.pk,event.pk])
        self.assertEqual(self.client.post(detail,{"action":"cancel","revision":1,"occurrence_date":"2027-03-28"}).status_code,302)
        self.assertEqual(self.client.post(self.add("event"),self.event_data(title="Private marker",visibility="private")).status_code,302)
        Event.objects.create(owner=self.mb,title="Other private",visibility="private",start=date(2027,3,21),end=date(2027,3,22))
        Event.objects.create(owner=self.ma,title="All day",start=date(2027,3,22),end=date(2027,3,24))
        url=reverse("calendar_export",args=[self.h.pk])+"?from=2027-03-21&days=31"
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response["Cache-Control"],"no-store")
        self.assertIn("attachment",response["Content-Disposition"])
        def events(r):
            return Calendar.from_ical(r.content).walk("VEVENT")
        items=events(response)
        self.assertEqual(len(items),3)
        timed=[e for e in items if str(e["SUMMARY"])==shared["title"]]
        self.assertEqual([e.decoded("DTSTART") for e in timed],
                         [datetime(2027,3,21,9,tzinfo=timezone.utc),datetime(2027,4,4,8,tzinfo=timezone.utc)])
        self.assertTrue(all(int(e["SEQUENCE"])==2 for e in timed))
        all_day=next(e for e in items if str(e["SUMMARY"])=="All day")
        self.assertEqual(all_day.decoded("DTEND"),date(2027,3,24))
        self.assertEqual([str(e["UID"]) for e in items],[str(e["UID"]) for e in events(self.client.get(url))])
        visible=events(self.client.get(url+"&scope=visible"))
        self.assertIn("Private marker",[str(e["SUMMARY"]) for e in visible])
        self.assertNotIn("Other private",[str(e["SUMMARY"]) for e in visible])
        self.client.force_login(self.c)
        self.assertEqual(self.client.get(url).status_code,404)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code,302)

    def test_ics_export_rejects_unsupported_range_and_scope(self):
        url=reverse("calendar_export",args=[self.h.pk])
        for query in ("?days=999","?scope=all","?from=bad"):
            self.assertEqual(self.client.get(url+query).status_code,400)


@skipUnless(connection.vendor == "postgresql", "real concurrent PostgreSQL transaction test")
class ConcurrentCompletionTests(TransactionTestCase):
    def test_only_one_same_revision_write_wins(self):
        from .services import completion
        h = Household.objects.create(name="Race probe")
        user = get_user_model().objects.create_user(username="race-probe")
        member = Membership.objects.create(user=user, household=h)
        item = Task.objects.create(owner=member, title="Race task")
        ready = Queue()
        results = []
        errors = []

        def worker():
            try:
                current = Membership.objects.get(pk=member.pk)
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    ready.put(cursor.fetchone()[0])
                results.append(completion(current, Task, item.pk, 1, False))
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        thread = Thread(target=worker, daemon=True)
        try:
            with transaction.atomic():
                # Uncommitted revision 2: the second transaction sees the old
                # committed revision, but must wait for this row lock.
                self.assertTrue(completion(member, Task, item.pk, 1, True))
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
                self.assertTrue(blocked, "second UPDATE never waited on first transaction")
            # The first transaction has now committed; the outer revision
            # predicate must be rechecked before the waiting update can write.
        finally:
            if thread.ident is not None:
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [False])
        item.refresh_from_db()
        self.assertTrue(item.done)
        self.assertEqual(item.revision, 2)

    def test_concurrent_create_reuses_committed_operation(self):
        from .forms import TaskForm
        from .services import create_entry
        h = Household.objects.create(name="Concurrent create")
        user = get_user_model().objects.create_user(username="creation-race")
        member = Membership.objects.create(user=user, household=h)
        payload = {"title":"Only once", "visibility":"shared", "operation_id":str(uuid4())}
        ready = Queue()
        results = []
        errors = []

        def worker():
            try:
                current = Membership.objects.get(pk=member.pk)
                form = TaskForm(payload)
                assert form.is_valid(), form.errors
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    ready.put(cursor.fetchone()[0])
                results.append(create_entry(current, form))
            except Exception as error:
                errors.append(error)
            finally:
                connections.close_all()

        thread = Thread(target=worker, daemon=True)
        try:
            with transaction.atomic():
                form = TaskForm(payload)
                self.assertTrue(form.is_valid(),form.errors)
                first = create_entry(member, form)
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
                self.assertTrue(blocked, "duplicate create did not wait for unique key")
        finally:
            if thread.ident is not None:
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results, [first])
        self.assertEqual(Task.objects.count(), 1)
        self.assertEqual(CreationReceipt.objects.get().item_id, first)

class EnrollmentTransactionTests(TransactionTestCase):
    def test_password_prompt_outside_atomic_block(self):
        from io import StringIO
        from unittest.mock import patch
        from django.core.management import call_command
        from django.contrib.auth import get_user_model

        def prompt(*args):
            self.assertFalse(connection.in_atomic_block)
            return "Synthetic-Password-753!test"

        with patch("familiengewebe.planner.management.commands.enroll_member.getpass",side_effect=prompt):
            call_command("enroll_member","synthetic-enrollee",new_household="Test",stdout=StringIO())
        user=get_user_model().objects.get(username="synthetic-enrollee")
        self.assertTrue(user.check_password("Synthetic-Password-753!test"))
        self.assertEqual(Membership.objects.filter(user=user).count(),1)

    def test_invalid_household_rejected_before_password_prompt(self):
        from unittest.mock import patch
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from django.contrib.auth import get_user_model

        for options in ({"new_household": "   "}, {"new_household": "x" * 101},
                        {"household_id": "not-a-uuid"}, {"household_id": str(uuid4())}):
            with self.subTest(options=options), patch(
                "familiengewebe.planner.management.commands.enroll_member.getpass"
            ) as prompt:
                with self.assertRaises(CommandError):
                    call_command("enroll_member", "invalid-enrollee", **options)
                prompt.assert_not_called()
        self.assertFalse(get_user_model().objects.filter(username="invalid-enrollee").exists())
        self.assertFalse(Household.objects.exists())
        self.assertFalse(Membership.objects.exists())
