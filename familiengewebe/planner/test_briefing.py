from datetime import date
from io import StringIO
import json
from django.contrib.auth import get_user_model
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from .briefing import build_briefing
from .models import Household, Membership, Event, Task, ShoppingItem


class DailyBriefingTests(TestCase):
    def setUp(self):
        User = get_user_model()
        a, b = [User.objects.create_user(username=n) for n in ("briefing-a", "briefing-b")]
        household = Household.objects.create(name="Synthetic")
        self.ma = Membership.objects.create(user=a, household=household)
        self.mb = Membership.objects.create(user=b, household=household)
        self.other = Membership.objects.create(user=a, household=Household.objects.create(name="Other"))
        self.today = date(2027, 1, 2)
        for owner, visibility in ((self.ma, "private"), (self.mb, "shared"),
                                  (self.mb, "private"), (self.other, "shared")):
            Task.objects.create(owner=owner, visibility=visibility, title="DO NOT PUBLISH",
                                due=self.today)
            Event.objects.create(owner=owner, visibility=visibility, title="DO NOT PUBLISH",
                                 start=self.today, end=date(2027, 1, 3))
            ShoppingItem.objects.create(owner=owner, visibility=visibility, title="DO NOT PUBLISH")
        Task.objects.create(owner=self.ma, title="DONE", due=self.today, done=True)
        Task.objects.create(owner=self.ma, title="OVERDUE", due=date(2027, 1, 1))
        Task.objects.create(owner=self.ma, title="TOMORROW", due=date(2027, 1, 3))
        Task.objects.create(owner=self.ma, title="NO DATE")

    def test_numeric_morning_and_evening_only_visible_data(self):
        morning = build_briefing(self.ma, "morning", today=self.today)
        self.assertIn("2 Termine, 2 offene Fristen", morning["body"])
        self.assertIn("Überfällig: 1; ohne Frist: 1", morning["body"])
        self.assertIn("Offene Einkaufsartikel: 2", morning["body"])
        evening = build_briefing(self.ma, "evening", today=self.today)
        self.assertIn("1 erledigt, 2 noch offen", evening["body"])
        self.assertIn("Morgen (03.01.): 0 Termine, 1 offene Fristen", evening["body"])
        self.assertEqual(evening["date"], "2027-01-03")
        for payload in (morning, evening):
            for title in ("DO NOT PUBLISH", "DONE", "OVERDUE", "TOMORROW", "NO DATE"):
                self.assertNotIn(title, payload["body"])

    @override_settings(ALLOWED_HOSTS=["family.example.invalid"])
    def test_command_binds_explicit_active_member(self):
        output = StringIO()
        call_command("family_briefing", member_id=self.ma.pk, period="morning", stdout=output)
        payload = json.loads(output.getvalue())
        self.assertEqual(set(payload), {"title", "body", "date", "click"})
        self.assertTrue(payload["click"].startswith("https://family.example.invalid/?briefing_date="))
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        with self.assertRaises(CommandError):
            call_command("family_briefing", member_id=self.ma.pk, period="morning", stdout=StringIO())

    def test_existing_briefing_contains_only_numeric_important_attention(self):
        from datetime import datetime, timedelta, timezone
        from .briefing import important_attention
        now=datetime(2027,1,2,5,tzinfo=timezone.utc)
        for owner, visibility in ((self.ma,"private"),(self.mb,"shared"),
                                  (self.mb,"private"),(self.other,"shared")):
            Task.objects.create(owner=owner,title="NO PUBLISH IMPORTANT",visibility=visibility,
                                important=True,due=self.today,warning_minutes=60)
            Event.objects.create(owner=owner,title="NO PUBLISH EVENT",visibility=visibility,
                                 important=True,start=self.today,end=date(2027,1,3),warning_minutes=120)
        Task.objects.create(owner=self.ma,title="NO PUBLISH LATE",important=True,due=date(2027,1,1))
        Task.objects.create(owner=self.ma,title="NO PUBLISH DONE",important=True,due=self.today,done=True)
        Task.objects.create(owner=self.ma,title="NO PUBLISH UNDATED",important=True)
        Task.objects.create(owner=self.ma,title="NO PUBLISH FAR",important=True,due=date(2027,2,1))
        expected={"events":2,"tasks":2,"overdue":1,"incomplete":False}
        self.assertEqual(important_attention(self.ma,now=now,until=now+timedelta(hours=24)),expected)
        result=build_briefing(self.ma,"morning",today=self.today,now=now)
        self.assertIn("2 Termine, 2 Aufgaben; 1 wichtige Aufgaben überfällig",result["body"])
        self.assertNotIn("NO PUBLISH",result["body"])
        self.assertEqual(important_attention(self.ma,now=now,until=now)["tasks"],0)
