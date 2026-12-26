from datetime import date, datetime, timedelta, timezone as tz

from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.test import TestCase
from django.urls import reverse

from .calendar_devices import issue_device
from .models import CalendarDevice, Event, Household, Membership, ShoppingItem
from .pwa_views import asset_version
from .tests import PlannerClient


class ReadingViewTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        self.home = Household.objects.create(name="Reading fixture")
        self.member = Membership.objects.create(household=self.home,
            user=get_user_model().objects.create_user(username="reader"))
        self.client.force_login(self.member.user)
        self.dashboard = reverse("dashboard", args=[self.home.pk])

    def test_online_pages_version_assets_but_the_offline_shell_does_not(self):
        page = self.client.get(self.dashboard + "?section=tasks")
        for name in ("planner.css", "offline.js", "appearance.js", "lists.js"):
            self.assertContains(page, f"planner/{name}?v={asset_version()}")
        self.assertNotContains(self.client.get("/offline/"), "?v=")

    def test_live_views_offer_a_refresh_that_keeps_the_current_view(self):
        for query in ("section=today", "section=calendar", "section=tasks", "section=wohnungssuche", "section=shopping&q=Milch"):
            page = self.client.get(f"{self.dashboard}?{query}")
            self.assertContains(page, "data-refresh>Aktualisieren</a>")
            self.assertContains(page, "data-stand>Stand ")
            self.assertContains(page, 'data-live="heading"')
            link = f"?{page.context['nav_query']}"
            self.assertEqual(self.client.get(self.dashboard + link).context["section"], page.context["section"])
        self.assertIn("q=Milch", link)
        self.assertContains(self.client.get(self.dashboard + "?section=wohnungssuche"), 'data-live="housing"')
        self.assertNotContains(self.client.get(self.dashboard + "?section=settings"), "data-refresh")

    def test_shopping_shows_the_latest_completed_and_search_finds_older(self):
        start = datetime(2026, 1, 1, tzinfo=tz.utc)
        ShoppingItem.objects.bulk_create([ShoppingItem(owner=self.member, title=f"Artikel {n:02}", done=True,
            reminder_since=start + timedelta(days=n)) for n in range(40)])
        ShoppingItem.objects.create(owner=self.member, title="Offen")
        page = self.client.get(self.dashboard + "?section=shopping")
        shown = [row.title for row in page.context["done_shopping"]]
        self.assertEqual(shown, [f"Artikel {n:02}" for n in range(39, 9, -1)])
        self.assertContains(page, "Erledigt (30+)")
        self.assertContains(page, "Ältere findest du über die Suche")
        self.assertFalse(page.context["truncated"])
        self.assertFalse(page.context["shopping_open_more"])
        found = self.client.get(self.dashboard + "?section=shopping&q=Artikel")
        self.assertEqual(len(found.context["done_shopping"]), 40)
        self.assertNotContains(found, "Ältere findest du über die Suche")

    def test_own_event_reads_first_and_opens_the_form_on_errors(self):
        event = Event.objects.create(owner=self.member, title="Zahnarzt", start=date(2027, 1, 2),
                                     end=date(2027, 1, 3))
        url = reverse("event_detail", args=[self.home.pk, event.pk])
        page = self.client.get(url)
        self.assertContains(page, "<h1>Zahnarzt</h1>", html=True)
        self.assertContains(page, "2. Januar 2027 (ganztägig)")
        self.assertContains(page, '<details id="edit-event">')
        failed = self.client.post(url, {"revision": 1, "action": "edit", "title": ""})
        self.assertContains(failed, '<details id="edit-event" open>', status_code=400)
        self.assertContains(failed, "<h1>Zahnarzt</h1>", status_code=400, html=True)

    def test_saved_settings_answer_on_their_own_page(self):
        page = self.client.post(reverse("notification_preferences", args=[self.home.pk]), {}, follow=True)
        self.assertContains(page, "Gespeichert.")
        self.assertContains(page, "<title>Einstellungen · Familiengewebe</title>", html=True)
        page = self.client.post(reverse("appearance_settings", args=[self.home.pk]),
                                {"action": "personal", "color": "#123456"}, follow=True)
        self.assertContains(page, "Gespeichert.")

    def test_revoking_a_device_needs_confirmation(self):
        issue_device(self.member.user, self.member.pk, "Tablet")
        device = CalendarDevice.objects.get()
        path = reverse("calendar_devices", args=[self.home.pk])
        self.assertEqual(self.client.post(path, {"action": "revoke", "device_id": device.pk}).status_code, 400)
        device.refresh_from_db()
        self.assertIsNone(device.revoked_at)
        page = self.client.post(path, {"action": "revoke", "device_id": device.pk, "confirm": "yes"}, follow=True)
        self.assertContains(page, "Der Gerätezugang ist widerrufen.")

    def test_use_renews_the_session(self):
        session = Session.objects.get()
        Session.objects.update(expire_date=session.expire_date - timedelta(days=10))
        response = self.client.get(self.dashboard)
        self.assertIn("sessionid", response.cookies)
        self.assertGreaterEqual(Session.objects.get().expire_date, session.expire_date - timedelta(minutes=5))
        self.client.logout()
        self.assertFalse(Session.objects.exists())
