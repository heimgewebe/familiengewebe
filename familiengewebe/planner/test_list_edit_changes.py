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
from .services import (assign_responsibility, completion, create_entry, remove_item, set_responsibility,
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

    def render_notice(self, member):
        out = StringIO()
        with self.settings(ALLOWED_HOSTS=["family.example.invalid"]):
            call_command("family_changes", member_id=member.pk, stdout=out)
        return json.loads(out.getvalue())

    def test_assignment_notice_is_recipient_specific_and_still_current(self):
        for model, category, label in ((Task, "tasks", "Aufgabe"),
                                       (ShoppingItem, "shopping", "Einkaufsartikel")):
            row = model.objects.create(owner=self.a, title="Synthetic responsibility")
            self.assertTrue(assign_responsibility(self.a, row.pk, 1, self.b.pk, model=model))
            self.assertIn(label + " dir zugewiesen", self.render_notice(self.b)["body"])
            self.assertNotIn("Synthetic responsibility", self.render_notice(self.b)["body"])
            self.assertIn(label + " zugewiesen", self.render_notice(self.c)["body"])
            self.assertNotIn("dir zugewiesen", self.render_notice(self.c)["body"])
            self.b.notify_entry_titles = True
            self.b.save(update_fields=["notify_entry_titles"])
            self.assertIn(label + " dir zugewiesen: Synthetic responsibility", self.render_notice(self.b)["body"])
            self.assertTrue(assign_responsibility(self.a, row.pk, 2, self.c.pk, model=model))
            self.assertNotIn("dir zugewiesen", self.render_notice(self.b)["body"])
            self.assertIn(label + " dir zugewiesen", self.render_notice(self.c)["body"])
            self.assertNotIn("Synthetic responsibility", json.dumps(
                ChangeNotice.objects.get(member=self.b, category=category).details))
            ChangeNotice.objects.all().delete()
            self.b.notify_entry_titles = False
            self.b.save(update_fields=["notify_entry_titles"])

    def test_change_details_are_personal_opt_in_and_currently_shared(self):
        item = ShoppingItem.objects.create(owner=self.a, title="Milch")
        self.assertTrue(completion(self.a, ShoppingItem, item.pk, 1, True))
        generic = self.render_notice(self.b)
        self.assertIn("Einkaufsartikel erledigt", generic["body"])
        self.assertNotIn("Milch", generic["body"])

        self.client.force_login(self.b.user)
        self.assertEqual(self.client.post(reverse("notification_preferences", args=[self.home]),
            {"notify_events":"yes", "notify_tasks":"yes", "notify_shopping":"yes",
             "notify_entry_titles":"yes", "member":self.a.pk}).status_code, 302)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertFalse(self.a.notify_entry_titles)
        self.assertTrue(self.b.notify_entry_titles)
        detailed = self.render_notice(self.b)
        self.assertIn("Einkaufsartikel erledigt: Milch", detailed["body"])
        self.assertNotIn(str(item.pk), detailed["body"])
        self.assertNotIn("Milch", json.dumps(ChangeNotice.objects.get(member=self.b).details))

        # A previously shared item can change its title while becoming private.
        self.assertTrue(update_item(self.a, ShoppingItem, item.pk, 2,
            dict(title="Nur privat", visibility="private", quantity="")))
        after = self.render_notice(self.b)
        self.assertIn("Einkaufsartikel nicht mehr geteilt", after["body"])
        self.assertNotIn("Milch", after["body"])
        self.assertNotIn("Nur privat", after["body"])

        self.assertEqual(self.client.post(reverse("notification_preferences", args=[self.home]),
            {"notify_events":"yes", "notify_tasks":"yes", "notify_shopping":"yes"}).status_code, 302)
        self.b.refresh_from_db()
        self.assertFalse(self.b.notify_entry_titles)

    def test_change_details_bound_multiple_changes_and_withdrawals(self):
        self.b.notify_entry_titles = True
        self.b.save(update_fields=["notify_entry_titles"])
        for i in range(7):
            form = ShoppingForm(dict(title=f"Artikel {i}", visibility="shared", operation_id=uuid4()))
            self.assertTrue(form.is_valid(), form.errors)
            create_entry(self.a, form)
        marker = ChangeNotice.objects.get(member=self.b, category="shopping")
        self.assertEqual(len(marker.details), 5)
        self.assertEqual(marker.overflow, 2)
        message = self.render_notice(self.b)
        self.assertIn("Einkaufsartikel hinzugefügt: Artikel 0", message["body"])
        self.assertIn("+ 2 weitere Änderungen (Einkaufsartikel)", message["body"])
        self.assertNotIn("Artikel 6", message["body"])
        self.assertLessEqual(len(message["body"].encode("utf-8")), 2048)

    def test_no_title_for_deleted_or_foreign_reference_and_no_control_characters(self):
        from .changes import enqueue_change
        self.b.notify_entry_titles = True
        self.b.save(update_fields=["notify_entry_titles"])
        foreign = ShoppingItem.objects.create(owner=self.outside, title="Foreign secret")
        shared = ShoppingItem.objects.create(owner=self.a, title="Private after delete")
        self.assertTrue(completion(self.a, ShoppingItem, shared.pk, 1, True))
        self.assertTrue(remove_item(self.a, ShoppingItem, shared.pk, 2))
        enqueue_change(self.a, ShoppingItem, action="updated", entry_id=foreign.pk, is_shared=True)
        other = ShoppingItem.objects.create(owner=self.a, title="Mehr\nZeilen\x1b " + "🍎" * 100)
        self.assertTrue(completion(self.a, ShoppingItem, other.pk, 1, True))
        message = self.render_notice(self.b)
        self.assertIn("Einkaufsartikel gelöscht", message["body"])
        self.assertNotIn("Private after delete", message["body"])
        self.assertNotIn("Foreign secret", message["body"])
        self.assertIn("Mehr Zeilen", message["body"])
        self.assertNotIn("\x1b", message["body"])
        self.assertLessEqual(len(message["body"].encode("utf-8")), 2048)
