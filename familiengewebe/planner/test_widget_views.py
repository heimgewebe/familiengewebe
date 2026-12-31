from base64 import b64encode
import uuid
from unittest.mock import patch
from datetime import date, datetime, timezone
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from .calendar_devices import authenticate_device, issue_device, revoke_device
from .housing import PREFIX
from .models import CalendarDevice, CreationReceipt, Event, Household, Membership, ShoppingItem, Task


class WidgetAccessTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.a = User.objects.create_user(username="a")
        self.b = User.objects.create_user(username="b")
        self.h = Household.objects.create(name="Family")
        self.ma = Membership.objects.create(user=self.a, household=self.h)
        self.mb = Membership.objects.create(user=self.b, household=self.h)
        self.other = Membership.objects.create(user=self.a, household=Household.objects.create(name="Other"))
        self.path = reverse("widget_snapshot")
        self.login, self.secret = issue_device(self.a, self.ma.pk, "Widget", scope="widget")

    def get(self, login=None, secret=None, **kw):
        raw = b64encode(f"{login or self.login}:{secret or self.secret}".encode()).decode()
        return self.client.get(self.path, {"from": "2027-01-02", "days": "7", **kw},
                               secure=True, HTTP_AUTHORIZATION="Basic " + raw)

    def test_shared_speaker_refuses_personal_widget(self):
        login, secret = issue_device(self.a, self.ma.pk, "Tablet", scope="personal_widget")
        self.assertEqual(self.get(scope="shared").json(), self.get().json())
        self.assertEqual(self.get(login, secret, scope="shared").status_code, 401)
        self.assertEqual(self.get(login, secret).status_code, 200)

    def test_optional_assignment_uses_current_member_color_without_identity(self):
        self.b.first_name = "Nicole"
        self.b.save(update_fields=["first_name"])
        self.mb.display_color = "#00aabb"
        self.mb.save(update_fields=["display_color"])
        Task.objects.create(owner=self.ma, title="Laundry", assignee=self.mb, color="#112233")
        ShoppingItem.objects.create(owner=self.ma, title="Milk", assignee=self.mb)
        for group in ("tasks", "shopping"):
            self.assertNotIn("assignment", self.get().json()[group]["items"][0])
            self.assertEqual(self.get(assignment="1").json()[group]["items"][0]["assignment"],
                             {"state": "assigned", "label": "Nicole", "color": "#00AABB"})
        self.mb.display_color = "#335577"
        self.mb.save(update_fields=["display_color"])
        self.assertEqual(self.get(assignment="1").json()["tasks"]["items"][0]["assignment"]["color"], "#335577")
        self.assertEqual(self.get(assignment="0").status_code, 400)

    def test_exact_shared_projection(self):
        for owner, visibility, title in [(self.ma, "shared", "Own shared"),
                                          (self.mb, "shared", "Other member shared"),
                                          (self.ma, "private", "Own private"),
                                          (self.mb, "private", "Other private"),
                                          (self.other, "shared", "Foreign household")]:
            Event.objects.create(owner=owner, visibility=visibility, title=title,
                                 start=date(2027, 1, 2), end=date(2027, 1, 3))
            Task.objects.create(owner=owner, visibility=visibility, title=title)
            ShoppingItem.objects.create(owner=owner, visibility=visibility, title=title)
        Task.objects.create(owner=self.ma, title="Completed task", done=True)
        ShoppingItem.objects.create(owner=self.ma, title="Completed purchase", done=True)
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.json()["schema_version"], 1)
        for group in ("events", "tasks", "shopping"):
            self.assertEqual({row["title"] for row in response.json()[group]["items"]},
                             {"Own shared", "Other member shared"})
        self.client.force_login(self.a)
        web = self.client.get(reverse("snapshot", args=[self.h.pk]),
                              {"from": "2027-01-02", "days": "7"}, secure=True)
        self.assertEqual(web.json(), response.json())
        self.assertNotIn("X-Familiengewebe-Offline-Editable", response)
        self.assertEqual(web["X-Familiengewebe-Offline-Editable"], str(Event.objects.get(owner=self.ma, title="Own shared").pk))
        self.assertEqual(self.get(household=str(self.other.household_id)).status_code, 400)
        self.assertEqual(self.get(days="365").status_code, 400)
        self.assertEqual(self.get(scope="private").status_code, 400)

    def test_widget_prioritizes_dated_tasks_before_projection_cap(self):
        Task.objects.bulk_create([Task(owner=self.ma, title=f"Undated {n}") for n in range(51)])
        Task.objects.create(owner=self.ma, title="Due later", due=date(2027, 1, 3))
        Task.objects.create(owner=self.mb, title="Due first", due=date(2027, 1, 2))
        Task.objects.create(owner=self.mb, title="Private hidden", due=date(2027, 1, 1), visibility="private")
        group = self.get().json()["tasks"]
        self.assertEqual([row["title"] for row in group["items"][:2]], ["Due first", "Due later"])
        self.assertEqual(len(group["items"]), 50)
        self.assertTrue(group["truncated"])
        self.assertNotIn("Private hidden", {row["title"] for row in group["items"]})

    def _housing_and_everyday_tasks(self):
        # Dated entries sort first, so unfiltered they would fill the cap completely.
        Task.objects.bulk_create([
            Task(owner=self.ma, title=f"{PREFIX}Lead {n}", due=date(2027, 1, 2), visibility=visibility)
            for visibility in ("shared", "private") for n in range(51)])
        Task.objects.create(owner=self.mb, title=PREFIX + "[P] Profile")
        Task.objects.create(owner=self.ma, title="Due later", due=date(2027, 1, 3))
        Task.objects.create(owner=self.mb, title="Undated")
        # Only the exact prefix marks a housing entry.
        Task.objects.create(owner=self.ma, title="Wohnungssuche besprechen")
        Task.objects.create(owner=self.ma, title="Own private", visibility="private")

    def test_housing_entries_never_displace_tasks_in_either_widget(self):
        self._housing_and_everyday_tasks()
        personal = issue_device(self.a, self.ma.pk, "Tablet", scope="personal_widget")
        shared = ["Due later", "Undated", "Wohnungssuche besprechen"]
        for credentials, expected in (((), shared), (personal, [*shared, "Own private"])):
            for options in ({}, {"appearance": "1", "assignment": "1"}):
                with self.subTest(personal=bool(credentials), options=options):
                    group = self.get(*credentials, **options).json()["tasks"]
                    self.assertEqual([row["title"] for row in group["items"]], expected)
                    self.assertFalse(group["truncated"])
        # The cap and its hint now count everyday tasks only.
        Task.objects.bulk_create([Task(owner=self.ma, title=f"Extra {n}") for n in range(47)])
        group = self.get().json()["tasks"]
        self.assertEqual((len(group["items"]), group["truncated"]), (50, False))
        Task.objects.create(owner=self.ma, title="One more")
        group = self.get().json()["tasks"]
        self.assertEqual((len(group["items"]), group["truncated"]), (50, True))

    def test_housing_entries_stay_in_every_other_projection(self):
        self._housing_and_everyday_tasks()
        before = list(Task.objects.order_by("pk").values())
        self.get()
        self.assertEqual(list(Task.objects.order_by("pk").values()), before)

        def titles(group):
            return [row["title"] for row in group["items"]]

        def read(scope, name, **query):
            raw = b64encode(":".join(issue_device(self.a, self.ma.pk, scope, scope=scope)).encode()).decode()
            return Client().get(reverse(name), query, secure=True, HTTP_AUTHORIZATION="Basic " + raw).json()

        window = {"from": "2027-01-02", "days": "7"}
        self.assertTrue(all(title.startswith(PREFIX)
                            for title in titles(read("assistant", "assistant_access", **window)["tasks"])))
        self.assertEqual(titles(read("personal_full", "calendar_assistant", kind="task", q="Lead 50")),
                         [PREFIX + "Lead 50"] * 2)
        self.client.force_login(self.a)
        web = self.client.get(reverse("snapshot", args=[self.h.pk]), window, secure=True).json()["tasks"]
        self.assertTrue(web["truncated"])
        self.assertIn(PREFIX + "Lead 0", titles(web))
        board = reverse("dashboard", args=[self.h.pk])
        self.assertContains(self.client.get(board, {"section": "wohnungssuche", "q": "Lead 50"}, secure=True), "Lead 50")
        # A stored deadline still shows up on its day in the calendar.
        self.assertContains(self.client.get(board, {"section": "calendar", "from": "2027-01-02"}, secure=True),
                            PREFIX + "Lead 0")

    def test_private_events_require_owner_opt_in_for_one_personal_credential(self):
        day = date(2027, 1, 2)
        instant = datetime(2027, 1, 2, 6, 30, tzinfo=timezone.utc)
        for owner, title in [(self.ma, "Mine"), (self.mb, "Theirs"), (self.other, "Elsewhere")]:
            Event.objects.create(owner=owner, visibility="private", title=title, start=day, end=day,
                                 start_at=instant, end_at=instant.replace(hour=19), zone="Europe/Berlin")
        ShoppingItem.objects.create(owner=self.ma, visibility="private", title="Not for widgets")
        tablet = issue_device(self.a, self.ma.pk, "Tablet", scope="personal_widget")
        phone = issue_device(self.a, self.ma.pk, "Phone", scope="personal_widget")
        path = reverse("calendar_devices", args=[self.h.pk])
        data = {"action": "widget_private_events", "device_id": tablet[0][7:], "enabled": "1"}
        self.assertEqual(self.get(*tablet, enabled="1").status_code, 400)
        self.client.force_login(self.b)
        self.assertEqual(self.client.post(path, data, secure=True).status_code, 404)
        self.client.force_login(self.a)
        self.assertEqual(self.client.post(path, {**data, "device_id": self.login[7:]}, secure=True).status_code, 404)
        self.assertEqual(self.client.post(path, {**data, "enabled": "yes"}, secure=True).status_code, 400)
        self.assertEqual(self.get(*tablet).json()["events"]["items"], [])
        self.assertEqual(self.client.post(path, data, secure=True).status_code, 302)
        self.assertContains(self.client.get(path, secure=True), "Eigene private Termine ausblenden", count=1)
        result = self.get(*tablet, days="31", appearance="1")
        self.assertEqual(result["Cache-Control"], "no-store")
        event, = result.json()["events"]["items"]
        self.assertEqual((event["title"], event["visibility"]), ("Mine", "private"))
        self.assertEqual(datetime.fromisoformat(event["start_at"].replace("Z", "+00:00")), instant)
        self.assertEqual(result.json()["shopping"]["items"], [])
        self.assertEqual(self.get(*phone).json()["events"]["items"], [])
        self.assertEqual(self.get().json()["events"]["items"], [])
        self.assertEqual(self.client.post(path, {**data, "enabled": "0"}, secure=True).status_code, 302)
        self.assertEqual(self.get(*tablet).json()["events"]["items"], [])
        revoke_device(self.a, tablet[0])
        self.assertEqual(self.client.post(path, data, secure=True).status_code, 404)
        self.assertEqual(self.get(*tablet).status_code, 401)

    def test_personal_widget_reads_only_own_open_private_tasks(self):
        for owner, visibility, title in [
            (self.ma, "shared", "Own shared"),
            (self.mb, "shared", "Other shared"),
            (self.ma, "private", "Own private"),
            (self.mb, "private", "Other private"),
            (self.other, "private", "Foreign household private"),
            (self.other, "shared", "Foreign household shared"),
        ]:
            Task.objects.create(owner=owner, visibility=visibility, title=title)
            Event.objects.create(owner=owner, visibility=visibility, title=title,
                                 start=date(2027, 1, 2), end=date(2027, 1, 3))
            ShoppingItem.objects.create(owner=owner, visibility=visibility, title=title)
        Task.objects.create(owner=self.ma, visibility="private", title="Completed private", done=True)
        login, secret = issue_device(self.a, self.ma.pk, "Personal iPad", scope="personal_widget")
        response = self.get(login, secret, days="31")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response.json()["schema_version"], 1)
        shared = {"Own shared", "Other shared"}
        self.assertEqual({row["title"] for row in response.json()["tasks"]["items"]},
                         shared | {"Own private"})
        for group in ("events", "shopping"):
            self.assertEqual({row["title"] for row in response.json()[group]["items"]}, shared)
        self.assertEqual({row["title"] for row in self.get().json()["tasks"]["items"]}, shared)
        self.client.force_login(self.a)
        web = self.client.get(reverse("snapshot", args=[self.h.pk]),
                              {"from": "2027-01-02", "days": "31"}, secure=True)
        self.assertEqual({row["title"] for row in web.json()["tasks"]["items"]}, shared)
        self.assertNotIn("X-Familiengewebe-Offline-Editable", response)
        self.assertEqual(self.get(login, secret, scope="private").status_code, 400)
        self.assertEqual(self.get(login, secret, household=str(self.other.household_id)).status_code, 400)
        self.assertIsNone(authenticate_device(login, secret))
        self.assertIsNone(authenticate_device(login, secret, scope="widget"))
        other_login, other_secret = issue_device(self.b, self.mb.pk, "Other iPad", scope="personal_widget")
        self.assertEqual({row["title"] for row in self.get(other_login, other_secret).json()["tasks"]["items"]},
                         shared | {"Other private"})
        revoke_device(self.a, login)
        self.assertEqual(self.get(login, secret).status_code, 401)
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(self.get(other_login, other_secret).status_code, 401)

    def test_no_session_or_caldav_fallback(self):
        login, secret = issue_device(self.a, self.ma.pk, "DAV")
        self.assertEqual(self.get(login, secret).status_code, 401)
        self.assertIsNone(authenticate_device(self.login, self.secret))
        self.assertEqual(authenticate_device(login, secret), self.ma)
        self.client.force_login(self.a)
        for header in ("", "Basic %%%", "Basic " + "x"*300, "Bearer " + self.secret):
            response = self.client.get(self.path, secure=True, HTTP_AUTHORIZATION=header)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(self.get(secret="x"*43).status_code, 401)
        self.assertEqual(self.client.post(self.path, secure=True).status_code, 405)

    def test_revocation_and_restore(self):
        self.assertEqual(self.get().status_code, 200)
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        self.assertEqual(self.get().status_code, 401)
        self.ma.active = True
        self.ma.save(update_fields=["active"])
        self.a.is_active = False
        self.a.save(update_fields=["is_active"])
        self.assertEqual(self.get().status_code, 401)
        self.a.is_active = True
        self.a.save(update_fields=["is_active"])
        revoke_device(self.a, self.login)
        self.assertEqual(self.get().status_code, 401)
        login, secret = issue_device(self.a, self.ma.pk, "New widget", scope="widget")
        self.assertEqual(self.get(login, secret).status_code, 200)
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(self.get(login, secret).status_code, 401)

    def test_enrollment_selects_immutable_scope(self):
        self.client.force_login(self.a)
        path = reverse("calendar_devices", args=[self.h.pk])
        response = self.client.post(path, {"action": "issue", "scope": "widget", "label": "Phone"}, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.path)
        login, secret = response.context["device_login"], response.context["device_password"]
        self.assertEqual(self.get(login, secret).status_code, 200)
        self.assertIsNone(authenticate_device(login, secret))
        self.assertEqual(CalendarDevice.objects.get(pk=login[7:]).scope, "widget")
        personal = self.client.post(path, {"action": "issue", "scope": "personal_widget", "label": "Personal iPad"}, secure=True)
        self.assertEqual(personal.status_code, 200)
        self.assertContains(personal, self.path)
        self.assertContains(personal, "deine eigenen offenen privaten Aufgaben")
        personal_login, personal_secret = personal.context["device_login"], personal.context["device_password"]
        self.assertEqual(CalendarDevice.objects.get(pk=personal_login[7:]).scope, "personal_widget")
        self.assertEqual(self.get(personal_login, personal_secret).status_code, 200)
        self.assertEqual(self.client.post(path, {"action": "issue", "scope": "private", "label": "Bad"}, secure=True).status_code, 400)

    def test_assistant_scope_and_shared_mutations(self):
        path = reverse("assistant_access")
        login, secret = issue_device(self.a, self.ma.pk, "Assistant", scope="assistant")
        auth = "Basic " + b64encode(f"{login}:{secret}".encode()).decode()
        client = Client(enforce_csrf_checks=True)
        def post(raw, **headers):
            return client.post(path, raw, content_type="application/json", secure=True,
                               **{"HTTP_AUTHORIZATION": auth, **headers})
        def create(kind, **fields):
            return {"action": "create", "kind": kind, "operation_id": str(uuid.uuid4()),
                    "fields": fields}
        for owner, visibility in ((self.ma, "private"), (self.mb, "private"), (self.other, "shared")):
            Task.objects.create(owner=owner, visibility=visibility, title="Hidden")
        for kind, model, fields in [
            ("task", Task, {"title": "Shared task", "due": "2027-01-02"}),
            ("shopping", ShoppingItem, {"title": "Milk", "quantity": "2"}),
            ("event", Event, {"title": "Visit", "start": "2027-01-02", "end": "2027-01-02",
                              "start_time": "15:00", "end_time": "16:00", "zone": "Europe/Berlin"}),
        ]:
            raw = create(kind, **fields)
            first = post(raw)
            self.assertEqual(first.status_code, 200, first.content)
            self.assertEqual(post(raw).json(), first.json())
            self.assertEqual(post({**raw, "fields": {**fields, "title": "Other"}}).status_code, 409)
            row = model.objects.get(pk=first.json()["item_id"])
            self.assertEqual((row.owner_id, row.visibility), (self.ma.pk, "shared"))
        response = client.get(path, {"from": "2027-01-02", "days": "7"},
                              secure=True, HTTP_AUTHORIZATION=auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual([x["title"] for x in response.json()["tasks"]["items"]], ["Shared task"])
        task = Task.objects.get(title="Shared task")
        change = {"action": "completion", "kind": "task", "operation_id": str(uuid.uuid4()),
                  "item_id": str(task.pk), "revision": 1, "done": True}
        result = post(change)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(post(change).json(), result.json())
        task.refresh_from_db()
        self.assertEqual((task.done, task.revision), (True, 2))
        self.assertEqual(post({**change, "operation_id": str(uuid.uuid4())}).status_code, 409)
        for hidden in Task.objects.filter(title="Hidden"):
            self.assertEqual(post({**change, "operation_id": str(uuid.uuid4()),
                                   "item_id": str(hidden.pk)}).status_code, 404)
        for raw in [create("task", title="Bad", visibility="private"),
                    create("task", title="Bad", owner="other"),
                    create("event", title="Bad", start="2027-01-02", end="2027-01-03",
                           frequency="daily", repeat_count=2),
                    {**change, "action": "delete"}, {**change, "action": "rename"}]:
            self.assertEqual(post(raw).status_code, 400)
        self.assertEqual(post(create("task", title="Origin"), HTTP_ORIGIN="https://other.invalid").status_code, 400)
        self.assertEqual(self.get(login, secret).status_code, 401)
        for scope in ("widget", "personal_widget", "caldav"):
            other_login, other_secret = issue_device(self.a, self.ma.pk, scope, scope=scope)
            other_auth = "Basic " + b64encode(f"{other_login}:{other_secret}".encode()).decode()
            self.assertEqual(post(create("task", title="Denied"), HTTP_AUTHORIZATION=other_auth).status_code, 401)
            self.assertEqual(client.get(path, secure=True, HTTP_AUTHORIZATION=other_auth).status_code, 401)
        self.assertEqual(client.get(path, secure=True).status_code, 401)
        from . import calendar_devices
        with patch.object(calendar_devices, "active_device", wraps=calendar_devices.active_device) as lookup:
            self.assertEqual(post(create("task", title="Wrong password"),
                                 HTTP_AUTHORIZATION="Basic " + b64encode(f"{login}:{'x'*43}".encode()).decode()).status_code, 401)
            self.assertEqual(lookup.call_count, 1)
            self.assertFalse(lookup.call_args.kwargs.get("lock", False))
        self.ma.active = False
        self.ma.save(update_fields=["active"])
        self.assertEqual(post(create("task", title="Inactive")).status_code, 401)
        self.ma.active = True
        self.ma.save(update_fields=["active"])
        revoke_device(self.a, login)
        self.assertEqual(post(create("task", title="Revoked")).status_code, 401)
        self.assertEqual(client.get(path, secure=True, HTTP_AUTHORIZATION=auth).status_code, 401)
        self.assertEqual(CreationReceipt.objects.count(), 4)

    def test_assistant_enrollment_and_restore_invalidation(self):
        self.client.force_login(self.a)
        response = self.client.post(reverse("calendar_devices", args=[self.h.pk]),
                                    {"action": "issue", "scope": "assistant", "label": "NABU"}, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("assistant_access"))
        login, secret = response.context["device_login"], response.context["device_password"]
        self.assertEqual(CalendarDevice.objects.get(pk=login[7:]).scope, "assistant")
        auth = "Basic " + b64encode(f"{login}:{secret}".encode()).decode()
        client = Client()
        self.assertEqual(client.get(reverse("assistant_access"), secure=True, HTTP_AUTHORIZATION=auth).status_code, 200)
        call_command("invalidate_restored_access", confirm_restored_database=True, stdout=StringIO())
        self.assertEqual(client.get(reverse("assistant_access"), secure=True, HTTP_AUTHORIZATION=auth).status_code, 401)

    def test_assistant_exact_external_contract(self):
        path = reverse("assistant_access")
        login, secret = issue_device(self.a, self.ma.pk, "Assistant", scope="assistant")
        auth = "Basic " + b64encode(f"{login}:{secret}".encode()).decode()
        client = Client(enforce_csrf_checks=True)
        def post(raw, target=path):
            return client.post(target, raw, content_type="application/json",
                               secure=True, HTTP_AUTHORIZATION=auth)
        item = ShoppingItem.objects.create(owner=self.mb, title="Shared shopping")
        other = ShoppingItem.objects.create(owner=self.other, title="Other household shopping")
        private = ShoppingItem.objects.create(owner=self.ma, visibility="private", title="Private shopping")
        def completion(row, revision=1, **overrides):
            return {"action": "completion", "kind": "shopping", "operation_id": str(uuid.uuid4()),
                    "item_id": str(row.pk), "revision": revision, "done": True, **overrides}
        raw = completion(item)
        result = post(raw)
        self.assertEqual(result.status_code, 200)
        receipt = result.json()
        self.assertEqual((receipt['done'], receipt['revision']), (True, 2))
        item.refresh_from_db()
        self.assertEqual((item.done, item.revision), (True, 2))
        self.assertEqual(post(completion(item)).status_code, 409)
        for override in ({"done": False}, {"revision": 2}):
            self.assertEqual(post({**raw, **override}).status_code, 409)
        for invalid_revision in ("1", 1.0, True, 0, 2147483647):
            self.assertEqual(post(completion(item, revision=invalid_revision)).status_code, 400)
        item.refresh_from_db()
        self.assertEqual((item.done, item.revision), (True, 2))
        self.assertEqual(CreationReceipt.objects.count(), 1)
        undo = completion(item, revision=receipt['revision'], done=False)
        self.assertEqual(post(undo).json()['revision'], 3)
        self.assertEqual(post(raw).json(), receipt)
        self.assertEqual(post(completion(item, revision=receipt['revision'], done=False)).status_code, 409)
        item.refresh_from_db()
        self.assertEqual((item.done, item.revision), (False, 3))
        for row in (other, private):
            self.assertEqual(post(completion(row)).status_code, 404)
            row.refresh_from_db()
            self.assertFalse(row.done)
        for override in ({"fields": {"title": "Changed"}}, {"visibility": "private"},
                         {"kind": "event"}, {"kind": "unknown"}, {"done": "true"}, {"extra": 1}):
            self.assertEqual(post(completion(item, revision=3, **override)).status_code, 400)
        for field in ("interval", "until", "notes", "created_by"):
            raw = {"action": "create", "kind": "event", "operation_id": str(uuid.uuid4()),
                   "fields": {"title": "Bad", "start": "2027-01-02", "end": "2027-01-03", field: "x"}}
            self.assertEqual(post(raw).status_code, 400)
        from . import offline_sync
        with patch.dict(offline_sync.MODELS, {"future_kind": ShoppingItem}):
            self.assertEqual(post({"action": "create", "kind": "future_kind",
                                   "operation_id": str(uuid.uuid4()),
                                   "fields": {"title": "Bad"}}).status_code, 400)
        self.assertEqual(post(completion(item, revision=3), path+"?extra=1").status_code, 400)
        client.cookies["sessionid"] = "synthetic"
        self.assertEqual(post(completion(item, revision=3)).status_code, 400)
        item.refresh_from_db()
        self.assertEqual((item.done, item.revision), (False, 3))
        self.assertEqual(CreationReceipt.objects.count(), 2)

    def test_opt_in_widget_appearance_preserves_visibility_and_legacy_schema(self):
        self.ma.display_color="#12AB34";self.ma.theme_colors={"Private theme":"#123456"}
        self.ma.save(update_fields=["display_color","theme_colors"])
        self.mb.display_color="#ABCDEF";self.mb.save(update_fields=["display_color"])
        for owner,visibility,title,color in (
                (self.ma,"shared","Own shared",""),(self.mb,"shared","Other shared","#112233"),
                (self.ma,"private","Own private","#AA0022"),(self.mb,"private","Other private","#CC0022"),
                (self.other,"shared","Foreign household","#DD0022")):
            Event.objects.create(owner=owner,title=title,visibility=visibility,color=color,
                start=date(2027,1,2),end=date(2027,1,3),important=True,warning_minutes=60)
            Task.objects.create(owner=owner,title=title,visibility=visibility,color=color,
                due=date(2027,1,2),important=True,warning_minutes=90)
            ShoppingItem.objects.create(owner=owner,title=title,visibility=visibility,color=color,important=True)
        legacy=self.get()
        explicit=self.get(appearance="1")
        self.assertEqual(explicit.status_code,200)
        for group in ("events","tasks","shopping"):
            old=legacy.json()[group]["items"]
            new=explicit.json()[group]["items"]
            self.assertEqual([{k:v for k,v in x.items() if k!="appearance"} for x in new],old)
            rows={x["title"]:x["appearance"] for x in new}
            self.assertEqual(set(rows),{"Own shared","Other shared"})
            self.assertEqual(rows["Own shared"]["color"],"#12AB34")
            self.assertEqual(rows["Other shared"]["color"],"#112233")
            self.assertTrue(rows["Own shared"]["important"])
        self.assertNotContains(explicit,"Private theme")
        self.assertNotContains(explicit,"#CC0022")
        self.assertNotContains(explicit,"#DD0022")
        self.assertEqual(self.get(appearance="true").status_code,400)
        personal=issue_device(self.a,self.ma.pk,"Synthetic personal",scope="personal_widget")
        data=self.get(*personal,appearance="1").json()
        self.assertEqual({x["title"] for x in data["tasks"]["items"]},
                         {"Own shared","Other shared","Own private"})
        for group in ("events","shopping"):
            self.assertEqual({x["title"] for x in data[group]["items"]},{"Own shared","Other shared"})
        self.client.force_login(self.a)
        web=self.client.get(reverse("snapshot",args=[self.h.pk]),{"from":"2027-01-02","days":"7","appearance":"1"},secure=True)
        self.assertEqual(web.json(),legacy.json())
