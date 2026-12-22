from datetime import date, timedelta
from io import StringIO
import json
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import transaction
from django.test import TestCase
from django.urls import reverse

from .forms import ShoppingForm
from .models import ChangeNotice, Event, Household, Membership, ShoppingItem, Task
from .services import (completion, create_entry, remove_item, set_responsibility,
                       update_item)
from .tests import PlannerClient


class ListEditChangesTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        home = Household.objects.create(name="Synthetic")
        self.a, self.b, self.c = [
            Membership.objects.create(household=home,
                user=get_user_model().objects.create_user(username=name))
            for name in ("a", "b", "c")]
        self.outside = Membership.objects.create(household=Household.objects.create(name="Outside"),
            user=get_user_model().objects.create_user(username="outside"))
        self.home = home.pk
        self.client.force_login(self.a.user)

    def test_edit_has_style_once_and_saves_same_revision(self):
        self.a.theme_colors = {"Theme": "#ABCDEF"}
        self.a.save(update_fields=["theme_colors"])
        item = ShoppingItem.objects.create(owner=self.a, title="Synthetic")
        dashboard = self.client.get(reverse("dashboard", args=[self.home]) + "?section=shopping")
        self.assertNotContains(dashboard, 'class="appearance-edit"')
        self.assertNotContains(dashboard, "Übernehmen")
        url = reverse("item_detail", args=[self.home, "shopping", item.pk])
        page = self.client.get(url)
        self.assertContains(page, "Übernehmen", count=1)
        self.assertContains(page, 'name="appearance_edit"', count=1)
        self.assertContains(page, 'name="color"', count=1)
        self.assertNotContains(page, 'Farbe und Wichtigkeit bearbeiten')
        payload = dict(action="edit", revision=1, title="Changed", visibility="shared",
                       quantity="2", theme="Theme", color="#FFFFFF", important="on",
                       appearance_edit="1")
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        item.refresh_from_db()
        self.assertEqual((item.title, item.quantity, item.color, item.important, item.revision),
                         ("Changed", "2", "#ABCDEF", True, 2))
        self.assertEqual(self.client.post(url, payload).status_code, 409)
        self.assertEqual(self.client.post(url, {**payload, "revision": 2, "theme": "Missing"}).status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.revision, 2)
        self.client.force_login(self.b.user)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_event_appearance_uses_definition_cas(self):
        day = date(2027, 1, 2)
        event = Event.objects.create(owner=self.a, title="Event", start=day, end=day+timedelta(days=1))
        url = reverse("event_detail", args=[self.home, event.pk])
        page = self.client.get(url)
        self.assertContains(page, 'name="color"', count=1)
        self.assertNotContains(page, 'Farbe und Wichtigkeit bearbeiten')
        self.assertEqual(self.client.post(url, dict(action="edit", revision=1, title="Event",
            visibility="shared", start=str(day), end=str(day), date_semantics="inclusive",
            frequency="none", repeat_count=1, appearance_edit="1",
            color="#aabbcc", important="on", warning_minutes=45)).status_code, 302)
        event.refresh_from_db()
        self.assertEqual((event.color, event.important, event.warning_minutes, event.revision),
                         ("#AABBCC", True, 45, 2))
        self.assertEqual(event.end, day+timedelta(days=1))

    def test_shopping_claim_release_privacy_and_stale_revision(self):
        row = ShoppingItem.objects.create(owner=self.b, title="Shared")
        url = reverse("list_responsibility", args=[self.home, "shopping", row.pk])
        self.assertEqual(self.client.post(url, dict(action="claim", revision=1)).status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.assignee_id, row.revision), (self.a.pk, 2))
        self.assertFalse(set_responsibility(self.c, row.pk, 2, True, model=ShoppingItem))
        self.assertFalse(set_responsibility(self.c, row.pk, 2, False, model=ShoppingItem))
        self.assertFalse(set_responsibility(self.b, row.pk, 1, False, model=ShoppingItem))
        page = self.client.get(reverse("dashboard", args=[self.home]) + "?section=shopping&responsibility=mine")
        self.assertEqual(page.context["open_shopping"], [row])
        self.assertContains(page, "Freigeben")
        self.assertTrue(set_responsibility(self.b, row.pk, 2, False, model=ShoppingItem))
        self.assertTrue(set_responsibility(self.a, row.pk, 3, True, model=ShoppingItem))
        self.assertTrue(update_item(self.b, ShoppingItem, row.pk, 4,
            dict(title="Shared", visibility="private", quantity="")))
        row.refresh_from_db()
        self.assertIsNone(row.assignee_id)
        self.assertFalse(set_responsibility(self.a, row.pk, 5, True, model=ShoppingItem))
        foreign = ShoppingItem.objects.create(owner=self.outside, title="Foreign")
        self.assertFalse(set_responsibility(self.a, foreign.pk, 1, True, model=ShoppingItem))
        self.a.active = False
        self.a.save(update_fields=["active"])
        unclaimed = ShoppingItem.objects.create(owner=self.b, title="Unclaimed")
        self.assertFalse(set_responsibility(self.a, unclaimed.pk, 1, True, model=ShoppingItem))

    def test_change_markers_commit_coalesce_and_exclude_private_own_and_foreign(self):
        self.c.notify_shopping = False
        self.c.save(update_fields=["notify_shopping"])
        op = uuid4()
        data = dict(title="Shared synthetic", visibility="shared", operation_id=op)
        form = ShoppingForm(data)
        self.assertTrue(form.is_valid(), form.errors)
        row_id = create_entry(self.a, form)
        notice = ChangeNotice.objects.get()
        self.assertEqual((notice.member_id, notice.category), (self.b.pk, "shopping"))
        before = notice.generation
        replay = ShoppingForm(data)
        self.assertTrue(replay.is_valid(), replay.errors)
        self.assertEqual(create_entry(self.a, replay), row_id)
        notice.refresh_from_db()
        self.assertEqual(notice.generation, before)
        self.assertTrue(completion(self.a, ShoppingItem, row_id, 1, False))
        notice.refresh_from_db()
        self.assertEqual(notice.generation, before)
        self.assertFalse(completion(self.a, ShoppingItem, row_id, 1, True))
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.assertTrue(completion(self.a, ShoppingItem, row_id, 2, True))
                raise RuntimeError("Rollback")
        notice.refresh_from_db()
        self.assertEqual(notice.generation, before)
        self.assertTrue(completion(self.a, ShoppingItem, row_id, 2, True))
        notice.refresh_from_db()
        self.assertNotEqual(notice.generation, before)
        self.assertEqual(ChangeNotice.objects.count(), 1)
        private = ShoppingItem.objects.create(owner=self.a, title="Private", visibility="private")
        prior = notice.generation
        self.assertTrue(remove_item(self.a, ShoppingItem, private.pk, 1))
        notice.refresh_from_db()
        self.assertEqual(notice.generation, prior)

    def test_exact_generation_ack_and_preferences(self):
        row = Task.objects.create(owner=self.a, title="Never send title")
        self.assertTrue(completion(self.a, Task, row.pk, 1, True))
        out = StringIO()
        with self.settings(ALLOWED_HOSTS=["family.example.invalid"]):
            call_command("family_changes", member_id=self.b.pk, stdout=out)
        message = json.loads(out.getvalue())
        self.assertNotIn(row.title, json.dumps(message))
        self.assertEqual(message["click"], "https://family.example.invalid/")
        old = message["generations"][0]
        self.assertTrue(completion(self.a, Task, row.pk, 2, False))
        call_command("family_changes", "--member-id", str(self.b.pk), "--ack", old, stdout=StringIO())
        self.assertTrue(ChangeNotice.objects.filter(member=self.b, category="tasks").exists())
        self.client.force_login(self.b.user)
        self.assertEqual(self.client.post(reverse("notification_preferences", args=[self.home]),
            {"notify_events":"yes", "notify_shopping":"yes", "member":self.a.pk}).status_code, 302)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertTrue(self.a.notify_tasks)
        self.assertFalse(self.b.notify_tasks)
        self.assertFalse(ChangeNotice.objects.filter(member=self.b, category="tasks").exists())
