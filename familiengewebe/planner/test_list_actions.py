from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Household, Membership, ShoppingItem, Task
from .services import shopping_suggestions
from .tests import PlannerClient


class ListActionTests(TestCase):
    client_class = PlannerClient

    def setUp(self):
        self.home = Household.objects.create(name="List fixture")
        self.a, self.b = [Membership.objects.create(household=self.home,
            user=get_user_model().objects.create_user(username=name)) for name in ("list-a", "list-b")]
        self.client.force_login(self.a.user)
        self.dashboard = reverse("dashboard", args=[self.home.pk])

    def mark(self, kind, row, **data):
        return self.client.post(reverse("mark", args=[self.home.pk, kind, row.pk]) + "?section=shopping",
                                {"revision": 1, "done": "true", **data}, follow=True)

    def test_overtaken_mark_returns_to_the_list(self):
        done = ShoppingItem.objects.create(owner=self.b, title="Bought elsewhere", done=True, revision=2)
        page = self.mark("shopping", done)
        self.assertEqual(page.status_code, 200)
        self.assertIsNone(page.context["notice"])
        edited = ShoppingItem.objects.create(owner=self.b, title="Edited elsewhere", revision=2)
        page = self.mark("shopping", edited)
        self.assertContains(page, "inzwischen geändert")
        self.assertContains(page, "Edited elsewhere")
        edited.refresh_from_db()
        self.assertEqual((edited.done, edited.revision), (False, 2))
        private = ShoppingItem.objects.create(owner=self.b, title="Hidden", visibility="private", done=True)
        page = self.mark("shopping", private)
        self.assertEqual(page.status_code, 404)
        self.assertNotContains(page, "Hidden", status_code=404)
        self.assertContains(page, "Zur Übersicht", status_code=404)

    def test_overtaken_claim_returns_to_the_list(self):
        task = Task.objects.create(owner=self.b, title="Claimed elsewhere", assignee=self.b, revision=2)
        page = self.client.post(reverse("responsibility", args=[self.home.pk, task.pk]) + "?section=tasks",
                                {"action": "claim", "revision": 1}, follow=True)
        self.assertContains(page, "inzwischen geändert")
        task.refresh_from_db()
        self.assertEqual(task.assignee_id, self.b.pk)

    def test_overtaken_edit_links_to_the_current_entry(self):
        row = ShoppingItem.objects.create(owner=self.a, title="Current", revision=2)
        url = reverse("item_detail", args=[self.home.pk, "shopping", row.pk]) + "?section=shopping"
        page = self.client.post(url, {"title": "Old", "visibility": "shared", "revision": 1})
        self.assertContains(page, 'href="' + url + '"', status_code=409)
        self.assertContains(self.client.get(url), "Current")

    def test_shopping_claim_page_for_other_members(self):
        row = ShoppingItem.objects.create(owner=self.b, title="Shared article")
        url = reverse("list_responsibility", args=[self.home.pk, "shopping", row.pk])
        page = self.client.get(self.dashboard + "?section=shopping")
        self.assertContains(page, url)
        self.assertNotContains(page, "Übernehmen")
        self.assertContains(self.client.get(url + "?section=shopping"), "Übernehmen")
        self.assertEqual(self.client.post(url, {"action": "claim", "revision": 1}).status_code, 302)
        self.assertContains(self.client.get(self.dashboard + "?section=shopping"), "Freigeben")
        hidden = ShoppingItem.objects.create(owner=self.b, title="Hidden", visibility="private")
        self.assertEqual(self.client.get(
            reverse("list_responsibility", args=[self.home.pk, "shopping", hidden.pk])).status_code, 404)

    def test_duplicate_hint_never_blocks_or_reveals_private_entries(self):
        add = reverse("add", args=[self.home.pk, "shopping"]) + "?section=shopping"
        ShoppingItem.objects.create(owner=self.b, title="Secret", visibility="private")
        ShoppingItem.objects.create(owner=self.b, title="Bread", done=True)
        for title, hint in (("Secret", False), ("Bread", False), ("Oat milk", False), ("oat MILK", True)):
            page = self.client.post(add, {"title": title, "visibility": "shared"}, follow=True)
            self.assertEqual("jetzt doppelt" in page.content.decode(), hint, title)
        self.assertEqual(ShoppingItem.objects.filter(title__iexact="oat milk").count(), 2)
        self.assertNotContains(self.client.get(self.dashboard + "?section=shopping&notice=unknown"), 'class="notice"')

    def test_suggestions_are_visible_past_articles_not_already_listed(self):
        for title, extra in (("Eggs", {}), ("eggs", {}), ("Rice", {}), ("Hidden", {"owner": self.b, "visibility": "private"}),
                             ("Own private", {"visibility": "private"})):
            ShoppingItem.objects.create(**{"owner": self.a, "title": title, "done": True, **extra})
        ShoppingItem.objects.create(owner=self.b, title="RICE")
        names = shopping_suggestions(self.a)
        self.assertEqual({name.casefold() for name in names}, {"eggs", "own private"})
        self.assertEqual(len(names), 2)
        page = self.client.get(self.dashboard + "?section=shopping")
        self.assertContains(page, '<option value="Own private">')

    def test_shopping_can_be_assigned_without_overwriting_other_claim(self):
        third = Membership.objects.create(household=self.home,
            user=get_user_model().objects.create_user(username="list-c"))
        self.b.user.first_name = "Nicole"
        self.b.user.save(update_fields=["first_name"])
        self.b.display_color = "#00AABB"
        self.b.save(update_fields=["display_color"])
        row = ShoppingItem.objects.create(owner=self.a, title="New assignment")
        url = reverse("list_responsibility", args=[self.home.pk, "shopping", row.pk])
        self.assertContains(self.client.get(url), "Zuweisen an")
        edit_url = reverse("item_detail", args=[self.home.pk, "shopping", row.pk])
        self.assertContains(self.client.get(edit_url), "Zuweisen an")
        self.assertNotContains(self.client.get(edit_url), ">list-b</option>")
        self.client.post(url, {"action": "assign", "revision": 1, "assignee": self.b.pk})
        row.refresh_from_db()
        self.assertEqual((row.assignee_id, row.revision), (self.b.pk, 2))
        page = self.client.get(self.dashboard + "?section=shopping")
        self.assertContains(page, 'data-entry-color="#00AABB"')
        self.assertContains(page, "Zuständig · Nicole")
        self.client.force_login(third.user)
        self.client.post(url, {"action": "assign", "revision": 2, "assignee": third.pk})
        row.refresh_from_db()
        self.assertEqual((row.assignee_id, row.revision), (self.b.pk, 2))
        self.client.force_login(self.a.user)
        third.active = False
        third.save(update_fields=["active"])
        self.client.post(url, {"action": "assign", "revision": 2, "assignee": third.pk})
        row.refresh_from_db()
        self.assertEqual((row.assignee_id, row.revision), (self.b.pk, 2))
