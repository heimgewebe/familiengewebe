from datetime import date, datetime, timezone as utc
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from .appearance import presentation, normalize_color, validate_themes
from .calendar_core import expand
from .models import Household, Membership, Event, Task, ShoppingItem
from .services import completion
from unittest.mock import patch


class AppearanceTests(TestCase):
    def setUp(self):
        h = Household.objects.create(name="Synthetic")
        User = get_user_model()
        self.a = Membership.objects.create(household=h,user=User.objects.create_user(username="a"))
        self.b = Membership.objects.create(household=h,user=User.objects.create_user(username="b"))
        self.other = Membership.objects.create(household=Household.objects.create(name="Other"),
            user=User.objects.create_user(username="c"))
        self.url = reverse("appearance_settings",args=[h.pk])

    def test_palette_member_bound_and_validation(self):
        self.client.force_login(self.a.user)
        self.assertEqual(self.client.post(self.url,{"action":"personal","color":"#12ab34","member":self.b.pk},secure=True).status_code,302)
        self.a.refresh_from_db();self.b.refresh_from_db()
        self.assertEqual(self.a.display_color,"#12AB34")
        self.assertEqual(self.b.display_color,"")
        self.assertEqual(self.client.post(self.url,{"action":"theme","name":"Travel","color":"#abcdef"},secure=True).status_code,302)
        self.assertEqual(self.client.post(self.url,{"action":"theme","name":"Bad","color":"red;url(x)"},secure=True).status_code,400)
        self.a.refresh_from_db()
        self.assertEqual(self.a.theme_colors,{"Travel":"#ABCDEF"})
        self.client.force_login(self.other.user)
        self.assertEqual(self.client.post(self.url,{"action":"personal","color":"#FFFFFF"},secure=True).status_code,404)
        self.assertEqual(normalize_color(""),"")
        with self.assertRaises(ValidationError):validate_themes({str(i):"#FFFFFF" for i in range(17)})

    def test_dynamic_inheritance_and_series(self):
        self.a.display_color="#12AB34";self.a.save(update_fields=["display_color"])
        event=Event.objects.create(owner=self.a,title="Synthetic",start=date(2027,1,1),
            end=date(2027,1,2),frequency="daily",repeat_count=2,important=True,warning_minutes=30)
        occ=list(expand(event))
        self.assertEqual([x.appearance["color"] for x in occ],["#12AB34"]*2)
        self.assertEqual(occ[1].appearance["warning_minutes"],30)
        self.assertEqual(occ[0].appearance["attention_at"],"2027-01-01T23:00:00+00:00")
        event.color="#FEDCBA";event.save(update_fields=["color"])
        self.assertEqual(list(expand(event))[0].appearance["color"],"#FEDCBA")
        task=Task.objects.create(owner=self.a,title="Task",due=date(2027,2,1),
            frequency="daily",important=True,color="#AABBCC",warning_minutes=90)
        with patch("familiengewebe.planner.services.timezone.localdate",return_value=date(2027,2,1)):
            self.assertTrue(completion(self.b,Task,task.pk,1,True))
        task.refresh_from_db()
        successor=Task.objects.get(pk=task.next_task_id)
        self.assertEqual((successor.color,successor.important,successor.warning_minutes),("#AABBCC",True,90))
        self.assertTrue(task.appearance["done"])
        self.assertEqual(successor.appearance["attention_at"],"2027-02-02T23:00:00+00:00")

    def test_no_deadline_no_urgency_and_private_rows_not_rendered(self):
        ShoppingItem.objects.create(owner=self.b,title="Foreign secret",visibility="private",color="#CC1122",important=True)
        item=ShoppingItem.objects.create(owner=self.a,title="Synthetic purchase",important=True)
        self.assertEqual(item.appearance["attention_at"],"")
        self.client.force_login(self.a.user)
        page=self.client.get(reverse("dashboard",args=[self.a.household_id])+"?section=shopping",secure=True)
        self.assertContains(page,"Synthetic purchase")
        self.assertNotContains(page,"Foreign secret")
        self.assertNotContains(page,"#CC1122")
        self.assertContains(page,"data-important=\"true\"")

    def test_owner_edits_entry_with_theme_revision_and_no_visibility_change(self):
        self.a.theme_colors={"Travel":"#AABBCC"};self.a.save(update_fields=["theme_colors"])
        item=Task.objects.create(owner=self.a,title="Synthetic own",visibility="private",due=date(2027,2,1))
        foreign=Task.objects.create(owner=self.b,title="Synthetic other")
        self.client.force_login(self.a.user)
        url=self.url+"?kind=task&id="+str(item.pk)
        response=self.client.post(url,{"action":"entry","theme":"Travel","color":"#000000",
            "important":"yes","warning_minutes":"90","revision":"1"},secure=True)
        self.assertEqual(response.status_code,302)
        item.refresh_from_db()
        self.assertEqual((item.color,item.important,item.warning_minutes,item.revision,item.visibility),
                         ("#AABBCC",True,90,2,"private"))
        self.assertEqual(self.client.post(url,{"action":"entry","revision":"1"},secure=True).status_code,409)
        self.assertEqual(self.client.post(url,{"action":"entry","revision":"2","warning_minutes":"10081"},secure=True).status_code,400)
        self.assertEqual(self.client.post(self.url+"?kind=task&id="+str(foreign.pk),
            {"action":"entry","revision":"1","color":"#ABCDEF"},secure=True).status_code,404)
        self.client.force_login(self.b.user)
        self.assertEqual(self.client.get(url,secure=True).status_code,404)

    def test_style_migration_refuses_data_loss(self):
        from importlib import import_module
        from django.apps import apps
        from django.db import connection
        from django.db.migrations.exceptions import IrreversibleError
        from types import SimpleNamespace
        guard=import_module("familiengewebe.planner.migrations.0014_entry_appearance").protect_appearance
        editor=SimpleNamespace(connection=connection)
        guard(apps,editor)
        self.a.theme_colors={"A":"#123456"};self.a.save(update_fields=["theme_colors"])
        with self.assertRaises(IrreversibleError):guard(apps,editor)
        self.a.theme_colors={};self.a.save(update_fields=["theme_colors"])
        ShoppingItem.objects.create(owner=self.a,title="Synthetic",important=True)
        with self.assertRaises(IrreversibleError):guard(apps,editor)

    def test_create_appearance_and_legacy_edit_do_not_reset(self):
        from uuid import uuid4
        self.client.force_login(self.a.user)
        url=reverse("add",args=[self.a.household_id,"task"])+"?section=tasks"
        key=str(uuid4())
        payload={"title":"New synthetic","visibility":"shared","due":"2027-02-01",
                 "operation_id":key,"color":"#12ab34","important":"on","warning_minutes":"90"}
        self.assertEqual(self.client.post(url,payload,secure=True).status_code,302)
        item=Task.objects.get(title="New synthetic")
        self.assertEqual((item.color,item.important,item.warning_minutes),("#12AB34",True,90))
        self.assertEqual(self.client.post(url,payload,secure=True).status_code,302)
        self.assertEqual(self.client.post(url,{**payload,"color":"#FFFFFF"},secure=True).status_code,409)
        edit=reverse("item_detail",args=[self.a.household_id,"task",item.pk])
        self.assertEqual(self.client.post(edit,{"title":"Renamed","visibility":"shared",
            "due":"2027-02-01","action":"edit","revision":"1"},secure=True).status_code,302)
        item.refresh_from_db()
        self.assertEqual((item.color,item.important,item.warning_minutes),("#12AB34",True,90))
        page=self.client.get(reverse("dashboard",args=[self.a.household_id])+"?section=tasks",secure=True)
        self.assertContains(page,"data-color-field")
        self.assertContains(page,"Vorwarnzeit in Minuten")

    def test_theme_creation_form_is_bound_to_the_actual_member(self):
        from uuid import uuid4
        from django.core.exceptions import PermissionDenied
        from .forms import TaskForm
        from .services import create_entry
        self.a.theme_colors={"Travel":"#AABBCC"}
        self.a.save(update_fields=["theme_colors"])
        payload={"title":"Synthetic theme","visibility":"shared","operation_id":str(uuid4()),"theme":"Travel"}
        form=TaskForm(payload,appearance_member=self.a)
        self.assertTrue(form.is_valid(),form.errors)
        with self.assertRaises(PermissionDenied):create_entry(self.b,form)
        key=create_entry(self.a,form)
        self.assertEqual(Task.objects.get(pk=key).color,"#AABBCC")
        forged=TaskForm({**payload,"theme":"Other"},appearance_member=self.a)
        self.assertFalse(forged.is_valid())

    def test_web_creation_theme_is_actual_members_palette(self):
        from uuid import uuid4
        self.a.theme_colors={"Travel":"#AABBCC"};self.a.save(update_fields=["theme_colors"])
        self.b.theme_colors={"Travel":"#111111","Foreign":"#222222"};self.b.save(update_fields=["theme_colors"])
        self.client.force_login(self.a.user)
        home=self.a.household_id
        page=self.client.get(reverse("dashboard",args=[home])+"?section=tasks",secure=True)
        self.assertContains(page,"Travel")
        self.assertNotContains(page,"Foreign")
        url=reverse("add",args=[home,"task"])+"?section=tasks"
        payload={"title":"Theme task","visibility":"shared","operation_id":str(uuid4()),
                 "theme":"Travel","color":"#000000","important":"on","warning_minutes":"90"}
        self.assertEqual(self.client.post(url,payload,secure=True).status_code,302)
        item=Task.objects.get(title="Theme task")
        self.assertEqual((item.owner_id,item.color,item.important,item.warning_minutes),
                         (self.a.pk,"#AABBCC",True,90))
        self.assertEqual(self.client.post(url,{**payload,"operation_id":str(uuid4()),
            "theme":"Foreign","title":"Bad theme"},secure=True).status_code,400)
        self.assertFalse(Task.objects.filter(title="Bad theme").exists())

    def test_shopping_dashboard_inherited_colors_have_constant_query_count(self):
        from datetime import timedelta
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from .views import _context

        self.a.display_color = "#12AB34"
        self.a.save(update_fields=["display_color"])
        self.b.display_color = "#ABCDEF"
        self.b.save(update_fields=["display_color"])
        start = date(2027, 1, 2)
        ShoppingItem.objects.create(owner=self.a, title="Own inherited")
        ShoppingItem.objects.create(owner=self.b, title="Other inherited", visibility="shared")
        ShoppingItem.objects.create(owner=self.b, title="Hidden", visibility="private")
        ShoppingItem.objects.create(owner=self.other, title="Outside")
        def observe():
            with CaptureQueriesContext(connection) as queries:
                context = _context(self.a, start, start + timedelta(days=7), section="shopping")
                colors = {item.title: item.appearance["color"] for item in context["shopping"]}
            return len(queries), colors
        small_count, small = observe()
        self.assertEqual(small, {"Own inherited":"#12AB34", "Other inherited":"#ABCDEF"})
        ShoppingItem.objects.bulk_create([
            ShoppingItem(owner=self.a if n%2 else self.b, title=f"Additional {n}", visibility="shared")
            for n in range(30)
        ])
        large_count, large = observe()
        self.assertEqual(len(large), 32)
        self.assertEqual(large["Additional 0"], "#ABCDEF")
        self.assertEqual(large["Additional 1"], "#12AB34")
        self.assertEqual(large_count, small_count)
