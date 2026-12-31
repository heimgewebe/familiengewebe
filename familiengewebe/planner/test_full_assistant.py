"""Synthetic tests: native calendar operations, stable replay, isolation."""
from uuid import uuid4
from datetime import date
from django.urls import reverse
from .models import Event
from .calendar_devices import issue_device, revoke_device
from .test_personal_assistant import PersonalAssistantTests


class FullCalendarTests(PersonalAssistantTests):
    def test_event_details_keep_everything_else_and_never_notify(self):
        from .models import ChangeNotice, EventInfo
        path = reverse("calendar_assistant")
        full, narrow = (issue_device(self.a, self.ma.pk, s, scope=s) for s in ("personal_full", "calendar_assist"))
        other = issue_device(self.b, self.mb.pk, "B", scope="personal_full")
        event = Event.objects.create(owner=self.ma, title="Serie", start=date(2027, 1, 4), end=date(2027, 1, 5), color="#33B679",
                                     visibility="shared", frequency="weekly", repeat_count=4, cancelled_dates=["2027-01-11"])
        before = Event.objects.filter(pk=event.pk).values().get()
        def edit(info, revision=1, auth=full, **extra):
            body = dict(kind="event", action="update", item_id=str(event.pk), revision=revision, operation_id=str(uuid4()),
                        fields={"info": info})
            body.update(extra)
            return body, self.post(body, path, auth)
        body, response = edit({"location": " Musterweg 1 ", "participants": "Kim"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["event"]["info"], {"location": "Musterweg 1", "program": "", "description": "",
                                                            "organizer": "", "participants": "Kim"})
        after = Event.objects.filter(pk=event.pk).values().get()
        self.assertEqual({k for k in before if before[k] != after[k]}, {"revision", "updated_at"})
        self.assertFalse(ChangeNotice.objects.exists())
        self.assertTrue(self.post(body, path, full).json()["replayed"])
        self.assertEqual(edit({"location": "Alt"})[1].status_code, 409)
        for invalid in ({}, {"reply": "yes"}, {"location": 1}, {"location": "x" * 301}, "text"):
            self.assertEqual(edit(invalid, 2)[1].status_code, 400, invalid)
        self.assertEqual(edit({"location": "x"}, 2, narrow)[1].status_code, 400)
        self.assertEqual(edit({"location": "x"}, 2, other)[1].status_code, 404)
        self.assertEqual(self.post(dict(kind="event", action="edit_occurrence", item_id=str(event.pk), revision=2, operation_id=str(uuid4()),
                                        occurrence_date="2027-01-18", fields={"info": {"location": "x"}}), path, full).status_code, 400)
        # Other notes, including the reply state, survive a partial change; an empty text clears one.
        EventInfo.objects.filter(event=event).update(reply="open", program="Bleibt")
        self.assertEqual(edit({"participants": "", "organizer": "Robin"}, 2)[1].status_code, 200)
        info = EventInfo.objects.get(event=event)
        self.assertEqual((info.location, info.participants, info.organizer, info.reply, info.program), ("Musterweg 1", "", "Robin", "open", "Bleibt"))
        # A shared event is readable with its notes; narrower scopes keep their contract.
        def read(auth):
            return self.client.get(path, {"item_id": str(event.pk)}, secure=True, HTTP_AUTHORIZATION=self.auth(auth)).json()["event"]
        self.assertEqual(read(other)["info"]["organizer"], "Robin")
        self.assertNotIn("info", read(narrow))

    def test_event_details_on_creation(self):
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "A", scope="personal_full")
        body = dict(kind="event", action="create", operation_id=str(uuid4()), visibility="private",
                    fields={"title": "Neu", "start": "2027-01-04", "info": {"location": "Musterweg 1"}})
        first = self.post(body, path, full).json()["event"]
        self.assertEqual((first["info"]["location"], first["revision"]), ("Musterweg 1", 1))
        body["fields"]["info"] = {"location": "Anders"}
        self.assertEqual(self.post(body, path, full).json()["event"], first)

    def test_claim_release_cas_replay_and_projection(self):
        from .models import Task
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "A", scope="personal_full")
        other = issue_device(self.b, self.mb.pk, "B", scope="personal_full")
        narrow = issue_device(self.a, self.ma.pk, "Cal", scope="calendar_assist")
        task = Task.objects.create(owner=self.mb, visibility="shared", title="Shared")
        take = dict(action="claim", kind="task", item_id=str(task.pk), revision=1, operation_id=str(uuid4()))
        for owner, visibility in ((self.mb, "private"), (self.other, "shared"), (self.ma, "private")):
            row = Task.objects.create(owner=owner, visibility=visibility, title="Denied")
            self.assertEqual(self.post(dict(take, item_id=str(row.pk)), path, full).status_code, 404)
        for invalid in (dict(take, revision=True), dict(take, assignee=str(self.mb.pk)),
                        {k:v for k,v in take.items() if k != "revision"}):
            self.assertEqual(self.post(invalid, path, full).status_code, 400)
        self.assertEqual(self.post(dict(take, kind="shopping"), path, full).status_code, 404)
        self.assertNotEqual(self.post(take, path, narrow).status_code, 200)
        def find(role, auth=full):
            return self.client.get(path, {"kind":"task", "responsibility":role},
                                   secure=True, HTTP_AUTHORIZATION=self.auth(auth)).json()["items"]
        self.assertEqual([r["id"] for r in find("unassigned")], [str(task.pk)])
        item = self.post(take, path, full).json()["item"]
        self.assertFalse(item["owned"])
        self.assertEqual(item["responsibility"], "mine")
        self.assertNotIn("assignee", item)
        self.assertEqual(find("mine"), [item])
        self.assertEqual(find("mine", other), [])
        self.assertEqual(find("unassigned"), [])
        self.assertEqual(self.post(take, path, other).status_code, 409)
        self.assertEqual(self.post(dict(take, revision=2), path, other).status_code, 409)
        self.assertTrue(self.post(take, path, full).json()["replayed"])
        release = dict(take, action="release", revision=2)
        self.assertEqual(self.post(release, path, full).status_code, 409)
        release["operation_id"] = str(uuid4())
        self.assertEqual(self.post(release, path, full).json()["item"]["responsibility"], "unassigned")
        self.assertEqual(self.post(take, path, full).json()["item"]["revision"], 3)
        task.refresh_from_db()
        self.assertIsNone(task.assignee_id)

    def test_shopping_claim_release_and_visibility(self):
        from .models import ShoppingItem
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "A", scope="personal_full")
        other = issue_device(self.b, self.mb.pk, "B", scope="personal_full")
        row = ShoppingItem.objects.create(owner=self.mb, visibility="shared", title="Shared")
        take = dict(action="claim", kind="shopping", item_id=str(row.pk), revision=1,
                    operation_id=str(uuid4()))
        for owner, visibility in ((self.mb, "private"), (self.other, "shared")):
            denied = ShoppingItem.objects.create(owner=owner, visibility=visibility, title="Denied")
            self.assertEqual(self.post(dict(take, item_id=str(denied.pk)), path, full).status_code, 404)
        item = self.post(take, path, full).json()["item"]
        self.assertEqual(item["responsibility"], "mine")
        self.assertTrue(self.post(take, path, full).json()["replayed"])
        self.assertEqual(self.post(dict(take, revision=2), path, other).status_code, 409)
        self.assertEqual(self.client.get(path, {"kind":"shopping", "responsibility":"mine"}, secure=True, HTTP_AUTHORIZATION=self.auth(full)).json()["items"], [item])
        release = dict(take, action="release", revision=2, operation_id=str(uuid4()))
        self.assertEqual(self.post(release, path, full).json()["item"]["responsibility"], "unassigned")
        row.refresh_from_db()
        self.assertIsNone(row.assignee_id)

    def test_prepare_validates_source_and_preserves_link_on_style_edit(self):
        from .models import Task
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "A", scope="personal_full")
        other = issue_device(self.b, self.mb.pk, "B", scope="personal_full")
        event = Event.objects.create(owner=self.ma, visibility="private", title="Visit",
                                     start=date(2027, 1, 2), end=date(2027, 1, 3))
        create = dict(action="prepare", kind="task", event_id=str(event.pk), revision=1,
                      fields={"title":"Bring", "lead_days":3}, visibility="private", operation_id=str(uuid4()))
        for days in (-1, 366, True, "2"):
            self.assertEqual(self.post(dict(create, fields={"title":"X", "lead_days":days}), path, full).status_code, 400)
        self.assertEqual(self.post(create, path, other).status_code, 404)
        self.assertEqual(self.post(dict(create, visibility="shared"), path, full).status_code, 409)
        self.assertEqual(self.post(dict(create, revision=2), path, full).status_code, 409)
        self.assertFalse(Task.objects.exists())
        item = self.post(create, path, full).json()["item"]
        self.assertTrue(item["preparation"])
        self.assertEqual(item["due"], "2026-12-30")
        self.assertEqual(self.post(create, path, full).json()["item"], item)
        self.assertEqual(Task.objects.count(), 1)
        edit = dict(kind="task", action="update", item_id=item["id"], revision=1,
                    fields={"important":True}, operation_id=str(uuid4()))
        self.assertTrue(self.post(edit, path, full).json()["item"]["preparation"])
        self.assertEqual(Task.objects.get().preparation_for_id, event.pk)
        self.assertEqual(self.get(path, full, plan="day", days="1", scope="shared").json()["tasks"]["items"], [])
        event.removed = True
        event.save()
        self.assertEqual(self.post(dict(create, operation_id=str(uuid4())), path, full).status_code, 404)

    def test_day_plan_reuses_visibility_and_merges_timed_intervals(self):
        from .models import Task, ShoppingItem
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "Full", scope="personal_full")
        narrow = issue_device(self.a, self.ma.pk, "Calendar", scope="calendar_assist")
        day = date(2027, 1, 2)
        for owner, visibility, title in ((self.ma, "private", "Own private"),
                (self.mb, "shared", "Other shared"), (self.mb, "private", "Foreign private"),
                (self.other, "shared", "Other household")):
            Task.objects.create(owner=owner, title=title, visibility=visibility, due=day)
            ShoppingItem.objects.create(owner=owner, title=title, visibility=visibility)
            from .models import EventInfo
            event = Event.objects.create(owner=owner, title=title, visibility=visibility,
                                         start=day, end=date(2027, 1, 3))
            EventInfo.objects.create(event=event, reply="open", reply_due=day, description="Not projected")
        Task.objects.create(owner=self.ma, title="Before", due=date(2027, 1, 1))
        Task.objects.create(owner=self.ma, title="Done", due=day, done=True)
        for start_time, end_time in (("09:00", "11:00"), ("10:30", "12:00")):
            response = self.post({"kind":"event", "action":"create",
                "operation_id":str(uuid4()), "visibility":"shared",
                "fields":{"title":"Timed", "start":day.isoformat(),
                          "start_time":start_time, "end_time":end_time}}, path, full)
            self.assertEqual(response.status_code, 200, response.content)
        response = self.get(path, full, plan="day", days="1")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        plan = response.json()
        self.assertEqual(plan["from"], day.isoformat())
        self.assertEqual(plan["tasks"]["items"][0]["due_state"], "before_day")
        self.assertEqual({row["title"] for row in plan["tasks"]["items"]},
                         {"Own private", "Other shared", "Before"})
        self.assertEqual({row["title"] for row in plan["shopping"]["items"]},
                         {"Own private", "Other shared"})
        self.assertEqual({row["title"] for row in plan["events"]["items"]},
                         {"Own private", "Other shared", "Timed"})
        self.assertEqual(plan["unoccupied_timed_intervals"], [
            {"start_at":"2027-01-01T23:00:00Z", "end_at":"2027-01-02T08:00:00Z"},
            {"start_at":"2027-01-02T11:00:00Z", "end_at":"2027-01-02T23:00:00Z"}])
        self.assertEqual(plan["overlapping_timed_intervals"], [
            {"start_at":"2027-01-02T09:30:00Z", "end_at":"2027-01-02T10:00:00Z"}])
        shared = self.get(path, full, plan="day", days="1", scope="shared").json()
        self.assertEqual({row["title"] for row in plan["reply_deadlines"]["items"]},
                         {"Own private", "Other shared"})
        self.assertNotIn("Not projected", str(plan))
        for key in ("tasks", "shopping", "events", "reply_deadlines"):
            self.assertNotIn("Own private", {row["title"] for row in shared[key]["items"]})
        self.assertEqual(self.get(path, narrow, plan="day", days="1").status_code, 400)
        for kw in ({"days":"7"}, {"days":"1", "q":"x"}, {"days":"1", "kind":"task"}):
            self.assertEqual(self.get(path, full, plan="day", **kw).status_code, 400)
        self.assertNotIn("tasks", self.get(path, full, days="1").json())

    def test_day_plan_prioritizes_before_limit_and_never_invents_gaps(self):
        from .models import Task
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "Full", scope="personal_full")
        day = date(2027, 1, 2)
        Task.objects.bulk_create([Task(owner=self.ma, title=f"Undated {i}") for i in range(52)])
        due = Task.objects.create(owner=self.ma, title="Due", due=day)
        for i in range(51):
            Event.objects.create(owner=self.ma, title=f"Event {i}", start=day,
                                 end=date(2027, 1, 3))
        plan = self.get(path, full, plan="day", days="1").json()
        self.assertTrue(plan["events"]["truncated"])
        self.assertIsNone(plan["unoccupied_timed_intervals"])
        self.assertIsNone(plan["overlapping_timed_intervals"])
        self.assertTrue(plan["tasks"]["truncated"])
        self.assertEqual(plan["tasks"]["items"][0]["id"], str(due.pk))
        self.assertEqual(plan["tasks"]["items"][0]["due_state"], "on_day")
        # A spring-transition day is 23 hours, not a synthetic fixed 24 hours.
        result = self.get(path, full, plan="day", days="1", **{"from":"2027-03-28"}).json()
        self.assertEqual(result["unoccupied_timed_intervals"], [
            {"start_at":"2027-03-27T23:00:00Z", "end_at":"2027-03-28T22:00:00Z"}])

    def test_full_calendar_projects_deadlines_without_event_identity_or_scope_escalation(self):
        from .models import Task
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "Full", scope="personal_full")
        narrow = issue_device(self.a, self.ma.pk, "Calendar", scope="calendar_assist")
        day = date(2027, 1, 2)
        own = Task.objects.create(owner=self.ma, title="Own due", due=day, visibility="private")
        shared = Task.objects.create(owner=self.mb, title="Shared due", due=day)
        Task.objects.create(owner=self.mb, title="Foreign due", due=day, visibility="private")
        Task.objects.create(owner=self.other, title="Other household", due=day)
        Task.objects.create(owner=self.ma, title="Done due", due=day, done=True)
        Task.objects.create(owner=self.ma, title="Outside range", due=date(2027, 1, 3))
        data = self.get(path, full, days="1").json()
        self.assertEqual(data["events"]["items"], [])
        self.assertEqual({row["id"] for row in data["task_deadlines"]["items"]}, {str(own.pk), str(shared.pk)})
        self.assertEqual({row["id"] for row in self.get(path, full, days="1", scope="shared").json()["task_deadlines"]["items"]}, {str(shared.pk)})
        self.assertEqual([row["id"] for row in self.get(path, full, q="Own").json()["task_deadlines"]["items"]], [str(own.pk)])
        self.assertNotIn("task_deadlines", self.get(path, narrow).json())
        self.assertNotIn("task_deadlines", self.get(self.shared, self.common_credentials).json())
        self.assertEqual(self.post({"kind": "event", "action": "remove",
            "operation_id": str(uuid4()), "item_id": str(own.pk)}, path, full).status_code, 404)
        self.assertTrue(Task.objects.filter(pk=own.pk).exists())
        self.assertEqual(Event.objects.count(), 0)

    def test_calendar_lifecycle(self):
        path = reverse("calendar_assistant")
        creds = issue_device(self.a, self.ma.pk, "calendar", scope="calendar_assist")
        def post(action, **fields):
            return self.post({"kind":"event", "action":action,
                              "operation_id":str(uuid4()), **fields}, path, creds)
        def get(**fields):
            return self.get(path, creds, **fields)
        raw = {"kind":"event", "action":"create", "operation_id":str(uuid4()),
               "visibility":"private", "fields":{"title":"Synthetic series","start":"2027-01-02",
                                                 "frequency":"daily","repeat_count":3}}
        r = self.post(raw,path,creds)
        self.assertEqual(r.status_code,200,r.content)
        event = r.json()["event"]
        self.assertEqual(event["end"],"2027-01-03")
        self.assertTrue(event["all_day"])
        self.assertTrue(event["owned"])
        self.assertEqual(self.post(raw,path,creds).json(),r.json())
        self.assertEqual(Event.objects.count(),1)
        key=event["id"]
        self.assertEqual(get(q="series").json()["events"]["items"][0]["event_id"],key)
        self.assertEqual(get(scope="shared").json()["events"]["items"],[])
        self.assertEqual(get(q="unknown").json()["events"]["items"],[])
        self.assertNotIn("tasks", get().json())
        self.assertEqual(self.get(path,self.credentials).status_code,401)
        self.assertEqual(self.get(path,self.common_credentials).status_code,401)
        self.assertEqual(self.get(self.shared,self.common_credentials).json()["events"]["items"],[])
        other=issue_device(self.b,self.mb.pk,"other",scope="calendar_assist")
        self.assertEqual(self.get(path,other).json()["events"]["items"],[])
        self.assertEqual(self.post({"kind":"event","action":"remove","operation_id":str(uuid4()),
                                   "item_id":key},path,other).status_code,404)
        self.assertEqual(post("cancel",item_id=key,occurrence_date="2027-01-03").status_code,200)
        self.assertEqual(len(get().json()["events"]["items"]),2)
        self.assertEqual(post("restore",item_id=key,occurrence_date="2027-01-03").status_code,200)
        self.assertEqual(post("update",item_id=key,revision=1,fields={"title":"stale"}).status_code,409)
        update={"kind":"event","action":"update","operation_id":str(uuid4()),
                "item_id":key,"fields":{"start":"2027-01-04","title":"Moved"}}
        r=self.post(update,path,creds)
        self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(r.json()["event"]["end"],"2027-01-05")
        self.assertEqual(self.post(update,path,creds).json()["event"],r.json()["event"])
        self.assertEqual(self.post({**update,"fields":{"title":"different"}},path,creds).status_code,409)
        self.assertEqual(post("remove",item_id=key).status_code,200)
        self.assertEqual(get().json()["events"]["items"],[])
        revoke_device(self.a,creds[0])
        self.assertEqual(get().status_code,401)

    def test_change_calendar_type_preserves_default_local_end_date(self):
        path = reverse("calendar_assistant")
        creds = issue_device(self.a, self.ma.pk, "Synthetic calendar", scope="calendar_assist")
        def post(action, **kw):
            return self.post({"kind": "event", "action": action,
                              "operation_id": str(uuid4()), **kw}, path, creds)
        created = post("create", visibility="private",
                       fields={"title": "Synthetic", "start": "2027-01-02"})
        self.assertEqual(created.status_code, 200)
        key = created.json()["event"]["id"]
        timed = post("update", item_id=key, fields={"start_time": "12:00", "end_time": "13:00"})
        self.assertEqual(timed.status_code, 200, timed.content)
        self.assertEqual(timed.json()["event"]["end"], "2027-01-02")
        self.assertFalse(timed.json()["event"]["all_day"])
        all_day = post("update", item_id=key, fields={"start_time": "", "end_time": ""})
        self.assertEqual(all_day.status_code, 200, all_day.content)
        self.assertEqual(all_day.json()["event"]["end"], "2027-01-03")
        self.assertTrue(all_day.json()["event"]["all_day"])
        shifted = post("update", item_id=key,
                       fields={"start": "2027-01-04", "start_time": "12:00", "end_time": "13:00"})
        self.assertEqual(shifted.status_code, 200, shifted.content)
        self.assertEqual(shifted.json()["event"]["end"], "2027-01-04")
        midnight = post("update", item_id=key, fields={"end": "2027-01-05", "end_time": "00:00"})
        self.assertEqual(midnight.status_code, 200, midnight.content)
        day = post("update", item_id=key, fields={"start_time": "", "end_time": ""})
        self.assertEqual(day.status_code, 200, day.content)
        self.assertEqual(day.json()["event"]["end"], "2027-01-05")
        midnight = post("update", item_id=key, fields={"start_time": "12:00", "end_time": "00:00"})
        self.assertEqual(midnight.status_code, 200, midnight.content)
        self.assertEqual(midnight.json()["event"]["end"], "2027-01-05")

    def test_native_mcp_client_against_real_django_endpoint(self):
        import io
        from email.message import Message
        from urllib.error import HTTPError
        from urllib.parse import urlsplit
        from familiengewebe.family_mcp import FamilyClient, FamilyError

        class Response(io.BytesIO):
            def __init__(self, response):
                super().__init__(response.content)
                self.status = response.status_code
                self.headers = Message()
                self.headers["Content-Type"] = response["Content-Type"]

        class LocalOpener:
            def __init__(self, django_client):
                self.client = django_client
                self.methods = []

            def open(self, request, timeout):
                url = urlsplit(request.full_url)
                self.methods.append(request.get_method())
                headers = {"secure": True, "HTTP_AUTHORIZATION": request.get_header("Authorization")}
                path = url.path + ("?" + url.query if url.query else "")
                if request.get_method() == "GET":
                    response = self.client.get(path, **headers)
                else:
                    response = self.client.post(path, request.data, content_type="application/json", **headers)
                if response.status_code != 200:
                    raise HTTPError(request.full_url, response.status_code, "synthetic", {}, io.BytesIO(response.content))
                if response["Cache-Control"] != "no-store":
                    raise AssertionError("private response must not be cached")
                return Response(response)

        def adapter(user, member):
            login, password = issue_device(user, member.pk, "Synthetic calendar", scope="calendar_assist")
            opener = LocalOpener(self.client)
            return FamilyClient({"origin": "https://family.example.invalid", "login": login,
                                 "password": password, "scope": "calendar_assist"}, opener=opener), opener, login

        client, opener, login = adapter(self.a, self.ma)
        other, _, _ = adapter(self.b, self.mb)
        start = "2027-01-02"
        result = client.calendar_action("create", fields={"title": "Synthetic",
                   "start": start, "frequency": "daily", "repeat_count": 3}, visibility="private")
        row = result["event"]
        key = row["id"]
        self.assertEqual((row["start"], row["end"], row["all_day"], row["visibility"]),
                         (start, "2027-01-03", True, "private"))
        self.assertEqual(opener.methods, ["POST"])
        self.assertEqual(client.calendar_get(key)["event"], row)
        with self.assertRaisesRegex(FamilyError, "nicht verfügbar"):
            client.calendar_action("get", item_id=key, scope="shared")
        self.assertEqual(Event.objects.get(pk=key).owner, self.ma)
        self.assertEqual(other.calendar_search(from_date=start)["events"]["items"], [])
        with self.assertRaisesRegex(FamilyError, "nicht verfügbar"):
            other.calendar_get(key)
        self.assertEqual(self.get(self.shared, self.common_credentials).json()["events"]["items"], [])
        self.assertEqual(client.calendar_search(from_date=start, scope="shared")["events"]["items"], [])
        opener.methods.clear()
        change = client.calendar_action("update", q="Synthetic", from_date=start,
                                        fields={"title": "Synthetic renamed"})
        self.assertEqual(change["event"]["title"], "Synthetic renamed")
        self.assertEqual(opener.methods, ["GET", "POST"])
        client.calendar_action("cancel", item_id=key, occurrence_date="2027-01-03")
        self.assertEqual(len(client.calendar_search(from_date=start)["events"]["items"]), 2)
        client.calendar_action("restore", item_id=key, occurrence_date="2027-01-03")
        self.assertEqual(len(client.calendar_search(from_date=start)["events"]["items"]), 3)
        client.calendar_action("create", fields={"title": "Synthetic renamed", "start": start},
                               visibility="private")
        opener.methods.clear()
        ambiguous = client.calendar_action("remove", q="Synthetic renamed", from_date=start)
        self.assertEqual(ambiguous["status"], "selection_required")
        self.assertEqual(len(ambiguous["candidates"]), 2)
        self.assertEqual(opener.methods, ["GET"])
        self.assertTrue(client.calendar_action("remove", item_id=key)["event"]["removed"])
        revoke_device(self.a, login)
        with self.assertRaisesRegex(FamilyError, "widerrufen"):
            client.calendar_search(from_date=start)


    def test_edit_occurrence_keeps_anchor_identity_and_privacy(self):
        from django.test import Client
        from icalendar import Calendar
        path = reverse("calendar_assistant")
        creds = issue_device(self.a, self.ma.pk, "Synthetic calendar", scope="calendar_assist")
        other = issue_device(self.b, self.mb.pk, "Synthetic other", scope="calendar_assist")
        def post(action, credential=creds, **fields):
            return self.post({"kind": "event", "action": action,
                              "operation_id": str(uuid4()), **fields}, path, credential)
        def search(day, credential=creds, **fields):
            return self.get(path, credential, **{"from": day, "days": "1", **fields})
        created = post("create", visibility="private",
                       fields={"title": "Synthetic series", "start": "2027-01-02",
                               "frequency": "daily", "repeat_count": 3})
        self.assertEqual(created.status_code, 200, created.content)
        key = created.json()["event"]["id"]
        anchor = "2027-01-03"
        stable = key + ":" + anchor
        raw = {"kind": "event", "action": "edit_occurrence", "operation_id": str(uuid4()),
               "item_id": key, "revision": 1, "occurrence_date": anchor,
               "fields": {"title": "Synthetic moved", "start": "2026-12-20",
                          "start_time": "12:00", "end_time": "13:00"}}
        result = self.post(raw, path, creds)
        self.assertEqual(result.status_code, 200, result.content)
        definition = result.json()["event"]
        self.assertEqual(definition["title"], "Synthetic series")
        self.assertEqual(definition["revision"], 2)
        self.assertEqual(definition["occurrence_overrides"][anchor]["start"], "2026-12-20")
        self.assertEqual(definition["occurrence_overrides"][anchor]["end"], "2026-12-20")
        self.assertEqual(self.post(raw, path, creds).json()["event"], definition)
        self.assertEqual(Event.objects.count(), 1)
        row = Event.objects.get(pk=key)
        self.assertEqual(row.series_start, date(2026, 12, 20))
        self.assertEqual(row.series_end, date(2027, 1, 5))
        moved = search("2026-12-20").json()["events"]["items"]
        self.assertEqual(len(moved), 1)
        self.assertEqual((moved[0]["id"], moved[0]["occurrence_date"], moved[0]["title"], moved[0]["all_day"]),
                         (stable, anchor, "Synthetic moved", False))
        self.assertEqual(search(anchor).json()["events"]["items"], [])
        self.assertEqual(search("2027-01-02").json()["events"]["items"][0]["title"], "Synthetic series")
        self.assertEqual(search("2026-12-20", other).json()["events"]["items"], [])
        self.assertEqual(search("2026-12-20", scope="shared").json()["events"]["items"], [])
        self.assertEqual(search("2026-12-20", self.common_credentials).status_code, 401)
        self.assertEqual(post("edit_occurrence", other, item_id=key, occurrence_date=anchor,
                              fields={"title": "Forbidden"}).status_code, 404)
        for fields in ({"visibility": "shared"}, {"frequency": "weekly"},
                       {"start": "2027-03-28", "start_time": "02:30", "end_time": "04:00"}):
            self.assertEqual(post("edit_occurrence", item_id=key, occurrence_date=anchor,
                                  fields=fields).status_code, 400)
        self.assertEqual(post("edit_occurrence", item_id=key, occurrence_date="2027-01-06",
                              fields={"title": "Invalid"}).status_code, 400)
        self.assertEqual(post("edit_occurrence", item_id=key, occurrence_date=anchor, revision=1,
                              fields={"title": "Stale"}).status_code, 409)
        self.assertEqual(post("update", item_id=key, fields={"frequency": "weekly"}).status_code, 400)
        self.assertEqual(Event.objects.get(pk=key).revision, 2)
        web = Client()
        web.force_login(self.a)
        export = reverse("calendar_export", args=[self.h.pk])
        response = web.get(export, {"from": "2026-12-20", "days": "1", "scope": "visible"}, secure=True)
        self.assertEqual(response.status_code, 200)
        entries = Calendar.from_ical(response.content).walk("VEVENT")
        self.assertEqual([str(e["UID"]) for e in entries], [stable + "@familiengewebe.invalid"])
        self.assertEqual([str(e["SUMMARY"]) for e in entries], ["Synthetic moved"])
        self.assertEqual(Calendar.from_ical(web.get(export, {"from": "2026-12-20", "days": "1"},
                                                    secure=True).content).walk("VEVENT"), [])
        self.assertEqual(post("update", item_id=key, fields={"title": "Synthetic renamed"}).status_code, 200)
        self.assertEqual(search("2026-12-20").json()["events"]["items"][0]["title"], "Synthetic moved")
        self.assertEqual(post("cancel", item_id=key, occurrence_date=anchor).status_code, 200)
        self.assertEqual(search("2026-12-20").json()["events"]["items"], [])
        self.assertEqual(post("edit_occurrence", item_id=key, occurrence_date=anchor,
                              fields={"title": "Cancelled"}).status_code, 400)
        self.assertEqual(post("restore", item_id=key, occurrence_date=anchor).status_code, 200)
        self.assertEqual(search("2026-12-20").json()["events"]["items"][0]["id"], stable)
        later = post("edit_occurrence", item_id=key, occurrence_date=anchor,
                     fields={"start": "2027-02-15"})
        self.assertEqual(later.status_code, 200, later.content)
        self.assertEqual(Event.objects.get(pk=key).series_end, date(2027, 2, 15))
        self.assertEqual(search("2027-02-15").json()["events"]["items"][0]["id"], stable)
        reset = post("reset_occurrence", item_id=key, occurrence_date=anchor)
        self.assertEqual(reset.status_code, 200, reset.content)
        self.assertEqual(reset.json()["event"]["occurrence_overrides"], {})
        self.assertEqual(search("2027-02-15").json()["events"]["items"], [])
        restored = search(anchor).json()["events"]["items"]
        self.assertEqual((restored[0]["id"], restored[0]["title"], restored[0]["all_day"]),
                         (stable, "Synthetic renamed", True))
        row.refresh_from_db()
        self.assertEqual((row.series_start, row.series_end), (date(2027, 1, 2), date(2027, 1, 5)))

    def test_web_occurrence_editor_reuses_series_authority(self):
        from django.test import Client
        row = Event.objects.create(owner=self.ma, visibility="private", title="Synthetic series",
            start=date(2027, 1, 2), end=date(2027, 1, 3), frequency="daily", repeat_count=3)
        web = Client()
        web.force_login(self.a)
        detail = reverse("event_detail", args=[self.h.pk, row.pk])
        anchor = "2027-01-03"
        self.assertContains(web.get(detail, {"occurrence_date": anchor}, secure=True),
                            "Nur dieses Vorkommen speichern")
        self.assertContains(web.get(detail, {"occurrence_date": anchor}, secure=True),
                            'id="id_occurrence_title"')
        self.assertEqual(web.get(detail, {"occurrence_date": "2027-01-06"}, secure=True).status_code, 400)
        fields = {"action": "edit_occurrence", "occurrence_date": anchor, "revision": 1,
                  "title": "Synthetic web edit", "start": "2027-02-01", "end": "2027-02-01",
                  "date_semantics": "inclusive", "visibility": "shared",
                  "frequency": "weekly", "repeat_count": 99}
        self.assertEqual(web.post(detail, fields, secure=True).status_code, 302)
        row.refresh_from_db()
        self.assertEqual((row.visibility, row.frequency, row.repeat_count, row.revision),
                         ("private", "daily", 3, 2))
        self.assertEqual(row.occurrence_overrides[anchor]["end"], "2027-02-02")
        self.assertEqual(web.post(detail, fields, secure=True).status_code, 409)
        web.force_login(self.b)
        self.assertEqual(web.get(detail, secure=True).status_code, 404)
        self.assertEqual(web.post(detail, {**fields, "revision": 2}, secure=True).status_code, 404)
        web.force_login(self.a)
        invalid = web.post(detail, {**fields, "revision": 2, "title": ""}, secure=True)
        self.assertContains(invalid, "Nur dieses Vorkommen speichern", status_code=400)
        row.refresh_from_db()
        self.assertEqual(row.revision, 2)
        self.assertEqual(web.post(detail, {"action": "reset_occurrence", "occurrence_date": anchor,
                                           "revision": 2}, secure=True).status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.occurrence_overrides, {})


class FullListTests(PersonalAssistantTests):
    def setUp(self):
        super().setUp()
        self.path = reverse("calendar_assistant")
        self.full = issue_device(self.a, self.ma.pk, "Synthetic full", scope="personal_full")
        self.other_full = issue_device(self.b, self.mb.pk, "Synthetic other", scope="personal_full")
        self.calendar = issue_device(self.a, self.ma.pk, "Synthetic calendar", scope="calendar_assist")

    def read_list(self, kind, credentials=None, **query):
        return self.client.get(self.path, {"kind": kind, **query}, secure=True,
                               HTTP_AUTHORIZATION=self.auth(credentials or self.full))

    def write_list(self, kind, action, credentials=None, **fields):
        raw = {"kind": kind, "action": action, "operation_id": str(uuid4()), **fields}
        return self.post(raw, self.path, credentials or self.full)

    def test_explicit_scope_and_membership(self):
        from .models import Task, ShoppingItem, CalendarDevice
        from django.test import Client
        for kind, model in (("task", Task), ("shopping", ShoppingItem)):
            for owner, visibility, title in (
                (self.ma, "private", "Own private"), (self.mb, "private", "Other private"),
                (self.ma, "shared", "Own shared"), (self.mb, "shared", "Other shared"),
                (self.other, "shared", "Foreign shared"),
            ):
                model.objects.create(owner=owner, visibility=visibility, title=title)
            response = self.read_list(kind)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Cache-Control"], "no-store")
            self.assertEqual({x["title"] for x in response.json()["items"]},
                             {"Own private", "Own shared", "Other shared"})
            self.assertEqual({x["title"] for x in self.read_list(kind, scope="shared").json()["items"]},
                             {"Own shared", "Other shared"})
            key = str(model.objects.get(title="Other private").pk)
            own = str(model.objects.get(title="Own private").pk)
            shared = str(model.objects.get(title="Other shared").pk)
            self.assertEqual(self.read_list(kind, item_id=key).status_code, 404)
            self.assertEqual(self.read_list(kind, item_id=own, scope="shared").status_code, 404)
            self.assertEqual(self.read_list(kind, self.calendar).status_code, 400)
            for credential in (self.credentials, self.common_credentials):
                self.assertEqual(self.read_list(kind, credential).status_code, 401)
            self.assertEqual(self.write_list(kind, "create", self.calendar, visibility="private",
                                            fields={"title": "Forbidden"}).status_code, 400)
            for action, fields in (("update", {"fields": {"title": "Forbidden"}}),
                                   ("remove", {}), ("completion", {"done": True})):
                self.assertEqual(self.write_list(kind, action, item_id=key, **fields).status_code, 404)
                self.assertEqual(self.write_list(kind, action, self.other_full, item_id=own, **fields).status_code, 404)
                if action != "completion":
                    self.assertEqual(self.write_list(kind, action, item_id=shared, **fields).status_code, 404)
            self.assertEqual(self.write_list(kind, "completion", item_id=shared, done=True).status_code, 200)
            self.assertEqual(self.read_list(kind, status="done").json()["items"][0]["id"], shared)
            self.assertEqual(self.write_list(kind, "completion", item_id=shared, done=False).status_code, 200)
            self.assertEqual(self.read_list(kind, status="done").json()["items"], [])
        web = Client()
        web.force_login(self.a)
        issued = web.post(reverse("calendar_devices", args=[self.h.pk]),
                          {"action": "issue", "scope": "personal_full", "label": "Synthetic web"}, secure=True)
        self.assertEqual(issued.status_code, 200)
        self.assertContains(issued, "eigene private Termine, Aufgaben und Einkäufe")
        self.assertEqual(issued["Cache-Control"], "no-store")
        self.assertEqual(CalendarDevice.objects.get(pk=issued.context["device_login"][7:]).scope, "personal_full")
        revoke_device(self.a, self.full[0])
        self.assertEqual(self.read_list("task").status_code, 401)

    def test_recurring_task_api_and_replay(self):
        from .models import Task
        from unittest.mock import patch
        raw = {"kind": "task", "action": "create", "operation_id": str(uuid4()),
               "visibility": "private", "fields": {"title": "Synthetic recurring",
               "due": "2027-01-31", "frequency": "monthly"}}
        result = self.post(raw, self.path, self.full)
        self.assertEqual(result.status_code, 200, result.content)
        row = result.json()["item"]
        self.assertEqual(row["frequency"], "monthly")
        self.assertIsNone(row["completed_at"])
        update = self.write_list("task", "update", item_id=row["id"], fields={"title": "Recurring renamed"})
        self.assertEqual(update.status_code, 200, update.content)
        self.assertEqual(update.json()["item"]["frequency"], "monthly")
        finish = {"kind": "task", "action": "completion", "operation_id": str(uuid4()),
                  "item_id": row["id"], "revision": 2, "done": True}
        with patch("familiengewebe.planner.services.timezone.localdate", return_value=date(2027, 2, 1)):
            completed = self.post(finish, self.path, self.full)
            self.assertEqual(completed.status_code, 200, completed.content)
            self.assertTrue(completed.json()["item"]["done"])
            self.assertIsNotNone(completed.json()["item"]["completed_at"])
            self.assertTrue(self.post(finish, self.path, self.full).json()["replayed"])
        successor = self.read_list("task", status="open").json()["items"][0]
        self.assertEqual((successor["due"], successor["frequency"], successor["visibility"]),
                         ("2027-03-31", "monthly", "private"))
        self.assertEqual(self.read_list("task", self.other_full).json()["items"], [])
        self.assertEqual(Task.objects.count(), 2)
        undo = self.write_list("task", "completion", item_id=row["id"], done=False, revision=3)
        self.assertEqual(undo.status_code, 200, undo.content)
        self.assertFalse(undo.json()["item"]["done"])
        self.assertEqual(Task.objects.count(), 1)

    def test_full_list_lifecycle_and_receipts(self):
        from .models import Task, ShoppingItem
        for kind, model, field, initial, changed in (
            ("task", Task, "due", "2027-01-03", "2027-01-05"),
            ("shopping", ShoppingItem, "quantity", "1 l", "2 l"),
        ):
            raw = {"kind": kind, "action": "create", "operation_id": str(uuid4()),
                   "visibility": "private", "fields": {"title": "Synthetic", field: initial}}
            response = self.post(raw, self.path, self.full)
            self.assertEqual(response.status_code, 200, response.content)
            row = response.json()["item"]
            key = row["id"]
            self.assertEqual((row[field], row["owned"], row["done"], row["visibility"]), (initial, True, False, "private"))
            self.assertEqual(self.post(raw, self.path, self.full).json(), response.json())
            self.assertEqual(model.objects.count(), 1)
            self.assertEqual(self.post({**raw, "visibility": "shared"}, self.path, self.full).status_code, 409)
            self.assertEqual(self.read_list(kind, item_id=key).json()["item"], row)
            updated = self.write_list(kind, "update", item_id=key, fields={field: changed})
            self.assertEqual(updated.status_code, 200, updated.content)
            self.assertEqual(updated.json()["item"][field], changed)
            self.assertEqual(self.write_list(kind, "update", item_id=key, revision=1,
                                             fields={"title": "Stale"}).status_code, 409)
            self.assertEqual(self.write_list(kind, "update", item_id=key, fields={field: ""}).status_code, 200)
            marked = self.write_list(kind, "completion", item_id=key, done=True)
            self.assertEqual(marked.status_code, 200)
            self.assertTrue(marked.json()["item"]["done"])
            self.assertEqual(self.read_list(kind, status="open").json()["items"], [])
            self.assertFalse(self.write_list(kind, "completion", item_id=key, done=False).json()["item"]["done"])
            self.assertEqual(self.read_list(kind, q="synthetic").json()["items"][0]["id"], key)
            self.assertEqual(self.read_list(kind, scope="shared").json()["items"], [])
            self.assertEqual(self.get(self.shared, self.common_credentials).json()["tasks" if kind == "task" else "shopping"]["items"], [])
            removal = {"kind": kind, "action": "remove", "operation_id": str(uuid4()), "item_id": key}
            removed = self.post(removal, self.path, self.full)
            self.assertEqual(removed.status_code, 200, removed.content)
            self.assertTrue(removed.json()["removed"])
            self.assertTrue(self.post(removal, self.path, self.full).json()["replayed"])
            self.assertEqual(self.post({**removal, "item_id": str(uuid4())}, self.path, self.full).status_code, 409)
            self.assertFalse(model.objects.exists())
            self.assertEqual(self.read_list(kind, item_id=key).status_code, 404)
            self.assertEqual(self.post(raw, self.path, self.full).status_code, 404)
            self.assertFalse(model.objects.exists())

    def test_full_credential_retains_calendar_access(self):
        r = self.post({"kind": "event", "action": "create", "operation_id": str(uuid4()),
                       "visibility": "private", "fields": {"title": "Synthetic event", "start": "2027-01-02"}},
                      self.path, self.full)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["event"]["all_day"])
        self.assertEqual(self.get(self.path, self.full).json()["events"]["items"][0]["title"], "Synthetic event")
        self.assertEqual(self.get(self.path, self.other_full).json()["events"]["items"], [])

    def test_missing_action_and_invalid_fields(self):
        for kind in ("task", "shopping"):
            self.assertEqual(self.post({"kind": kind, "operation_id": str(uuid4())},
                                       self.path, self.full).status_code, 400)
            self.assertEqual(self.write_list(kind, "create", visibility="private",
                                            fields={"title": "Synthetic", "owner": self.mb.pk}).status_code, 400)
            self.assertEqual(self.write_list(kind, "create", visibility="private",
                                            fields={"title": "Synthetic", "visibility": "shared"}).status_code, 400)
        self.assertEqual(self.read_list("task", status="invalid").status_code, 400)

    def test_native_list_adapter_against_django(self):
        import io
        from email.message import Message
        from urllib.error import HTTPError
        from urllib.parse import urlsplit
        from familiengewebe.family_mcp import FamilyClient, FamilyError
        django_client = self.client
        calls = []
        lost = set()
        class Response(io.BytesIO):
            def __init__(self, response):
                super().__init__(response.content)
                self.status = response.status_code
                self.headers = Message()
                self.headers["Content-Type"] = response["Content-Type"]
        class Opener:
            def open(self, request, timeout):
                uri = urlsplit(request.full_url)
                path = uri.path + ("?" + uri.query if uri.query else "")
                headers = {"secure": True, "HTTP_AUTHORIZATION": request.get_header("Authorization"),
                           "HTTP_X_FAMILIENGEWEBE_APPEARANCE": request.get_header("X-familiengewebe-appearance", "")}
                calls.append(request.get_method())
                if request.get_method() == "GET":
                    response = django_client.get(path, **headers)
                else:
                    response = django_client.post(path, request.data, content_type="application/json", **headers)
                if response.status_code != 200:
                    raise HTTPError(request.full_url, response.status_code, "synthetic", {}, io.BytesIO(response.content))
                assert response["Cache-Control"] == "no-store"
                if request.get_method() == "POST" and "next" in lost:
                    lost.remove("next")
                    raise TimeoutError("synthetic response lost after server commit")
                return Response(response)
        def adapter(credential):
            return FamilyClient({"origin": "https://family.example.invalid", "login": credential[0],
                                 "password": credential[1], "scope": "personal_full"}, opener=Opener())
        client, other = adapter(self.full), adapter(self.other_full)
        for kind in ("task", "shopping"):
            row = client.list_action(kind, "create", fields={"title": "Synthetic fixture",
                "color": "#12ab34", "important": True}, visibility="private")["item"]
            self.assertEqual((row["revision"], row["owned"]), (1, True))
            self.assertEqual(row["appearance"]["configured_color"], "#12AB34")
            self.assertTrue(row["appearance"]["important"])
            key = row["id"]
            self.assertEqual(other.list_search(kind)["items"], [])
            with self.assertRaisesRegex(FamilyError, "nicht verfügbar"):
                other.list_action(kind, "get", item_id=key)
            calls.clear()
            row = client.list_action(kind, "update", q="Synthetic", fields={"title": "Synthetic renamed"})["item"]
            self.assertEqual((row["id"], row["title"], row["revision"]), (key, "Synthetic renamed", 2))
            self.assertEqual(row["appearance"]["configured_color"], "#12AB34")
            self.assertTrue(row["appearance"]["important"])
            self.assertEqual(calls, ["GET", "POST"])
            self.assertTrue(client.list_action(kind, "completion", item_id=key, done=True)["item"]["done"])
            self.assertFalse(client.list_action(kind, "completion", item_id=key, done=False)["item"]["done"])
            client.list_action(kind, "create", fields={"title": "Synthetic renamed"}, visibility="private")
            calls.clear()
            selection = client.list_action(kind, "remove", q="Synthetic renamed")
            self.assertEqual(selection["status"], "selection_required")
            self.assertEqual(len(selection["candidates"]), 2)
            self.assertEqual(calls, ["GET"])
            self.assertTrue(client.list_action(kind, "remove", item_id=key)["removed"])
            self.assertEqual(len(client.list_search(kind)["items"]), 1)
        from familiengewebe.family_mcp import UncertainWrite
        from .models import Task, ShoppingItem, CreationReceipt
        for kind, model in (("event", Event), ("task", Task), ("shopping", ShoppingItem)):
            fields = {"title": "Synthetic retry fixture"}
            if kind == "event":
                fields["start"] = "2027-01-03"
            def create(api, operation_id=None, **extra):
                options = {"fields": fields, "visibility": "private",
                           "operation_id": operation_id, **extra}
                return (api.calendar_action("create", **options) if kind == "event"
                        else api.list_action(kind, "create", **options))
            count = model.objects.count()
            lost.add("next")
            calls.clear()
            with self.assertRaises(UncertainWrite) as caught:
                create(client)
            unknown = caught.exception.result
            self.assertEqual(unknown["status"], "outcome_unknown")
            self.assertEqual((unknown["kind"], unknown["action"]), (kind, "create"))
            self.assertEqual(calls, ["POST"])
            self.assertNotIn("fields", unknown)
            operation = unknown["operation_id"]
            self.assertEqual(model.objects.count(), count + 1)
            restarted = adapter(self.full)
            calls.clear()
            proof = restarted.operation_status(kind, operation)
            self.assertEqual(proof["status"], "committed")
            self.assertEqual(calls, ["GET"])
            key = proof["item_id"]
            self.assertEqual(other.operation_status(kind, operation)["status"], "not_observed")
            wrong_kind = "task" if kind != "task" else "shopping"
            self.assertEqual(restarted.operation_status(wrong_kind, operation)["status"], "not_observed")
            replay = create(restarted, operation_id=operation)
            self.assertEqual(replay["event" if kind == "event" else "item"]["id"], key)
            self.assertEqual(model.objects.count(), count + 1)
            with self.assertRaisesRegex(FamilyError, "Konflikt"):
                create(restarted, operation_id=operation, fields={**fields, "title": "Different"})
            self.assertEqual(model.objects.count(), count + 1)
            self.assertEqual(CreationReceipt.objects.filter(member=self.ma, operation_id=operation).count(), 1)
            # Intentional second identical item remains possible via a new ID.
            create(restarted)
            self.assertEqual(model.objects.count(), count + 2)
            remove_id = str(uuid4())
            calls.clear()
            def remove(api, **options):
                return (api.calendar_action("remove", **options) if kind == "event"
                        else api.list_action(kind, "remove", **options))
            with self.assertRaisesRegex(FamilyError, "exakter Ziel-ID"):
                remove(restarted, q="Synthetic retry fixture", operation_id=remove_id)
            self.assertEqual(calls, [])
            lost.add("next")
            with self.assertRaises(UncertainWrite) as caught:
                remove(restarted, item_id=key, revision=1, operation_id=remove_id)
            self.assertEqual(caught.exception.result["operation_id"], remove_id)
            self.assertEqual(caught.exception.result["item_id"], key)
            self.assertEqual(caught.exception.result["revision"], 1)
            self.assertEqual(calls, ["POST"])
            again = adapter(self.full)
            self.assertEqual(again.operation_status(kind, remove_id)["item_id"], key)
            self.assertTrue(remove(again, item_id=key, revision=1, operation_id=remove_id)["event"]["removed"]
                            if kind == "event" else
                            remove(again, item_id=key, revision=1, operation_id=remove_id)["removed"])
            self.assertEqual(again.operation_status(kind, operation)["status"], "committed")
            if kind == "event":
                self.assertTrue(model.objects.get(pk=key).removed)
            else:
                self.assertFalse(model.objects.filter(pk=key).exists())
        revoke_device(self.a, self.full[0])
        with self.assertRaisesRegex(FamilyError, "widerrufen"):
            client.list_search("task")

    def test_receipt_status_authority_and_strict_query(self):
        from .models import CreationReceipt, Task
        operation = str(uuid4())
        query = {"kind": "task", "operation_id": operation}
        def status(credential, **override):
            return self.client.get(self.path, {**query, **override}, secure=True,
                                   HTTP_AUTHORIZATION=self.auth(credential))
        self.assertEqual(status(self.full).json()["status"], "not_observed")
        self.assertFalse(CreationReceipt.objects.exists())
        self.assertEqual(status(self.calendar).status_code, 400)
        for cred in (self.credentials, self.common_credentials):
            self.assertEqual(status(cred).status_code, 401)
        for extra in ({"scope": "shared"}, {"q": "fixture"}, {"operation_id": "bad"}, {"kind": "unknown"}):
            self.assertEqual(status(self.full, **extra).status_code, 400)
        self.assertEqual(self.client.get(self.path + "?kind=task&operation_id=" + operation + "&operation_id=" + operation,
                                        secure=True, HTTP_AUTHORIZATION=self.auth(self.full)).status_code, 400)
        raw = {"kind": "task", "action": "create", "operation_id": operation,
               "fields": {"title": "Synthetic receipt"}, "visibility": "private"}
        self.assertEqual(self.post(raw, self.path, self.full).status_code, 200)
        result = status(self.full)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result["Cache-Control"], "no-store")
        self.assertEqual(result.json(), {"schema_version": 1, "kind": "task", "operation_id": operation,
                                          "status": "committed", "item_id": str(Task.objects.get().pk)})
        self.assertEqual(status(self.other_full).json()["status"], "not_observed")
        self.assertNotIn("item_id", status(self.other_full).json())
        self.assertEqual(status(self.full, kind="event").json()["status"], "not_observed")
        self.assertEqual(CreationReceipt.objects.count(), 1)
        revoke_device(self.a, self.full[0])
        self.assertEqual(status(self.full).status_code, 401)


    def test_v9_full_assistant_appearance_owner_revision_and_legacy(self):
        from .models import Task, ShoppingItem, CreationReceipt
        self.ma.display_color="#12AB34"
        self.ma.theme_colors={"Not projected":"#F1F1F1"}
        self.ma.save(update_fields=["display_color","theme_colors"])
        self.mb.display_color="#AB12CD";self.mb.save(update_fields=["display_color"])
        raw={"kind":"task","action":"create","operation_id":str(uuid4()),"visibility":"private",
             "fields":{"title":"Synthetic style","due":"2027-01-02","color":"#aabbcc",
                       "important":True,"warning_minutes":90}}
        response=self.post(raw,self.path,self.full)
        self.assertEqual(response.status_code,200,response.content)
        row=response.json()["item"]; key=row["id"]
        self.assertEqual((row["appearance"]["configured_color"],row["appearance"]["important"],
                          row["appearance"]["configured_warning_minutes"]),("#AABBCC",True,90))
        self.assertEqual(self.post(raw,self.path,self.full).json(),response.json())
        self.assertEqual(self.post({**raw,"fields":{**raw["fields"],"color":"#000000"}},
                                    self.path,self.full).status_code,409)
        self.assertNotIn("appearance",self.read_list("task",item_id=key).json()["item"])
        def read(kind,credential=None,**query):
            return self.client.get(self.path,{"kind":kind,**query},secure=True,
                HTTP_AUTHORIZATION=self.auth(credential or self.full),
                HTTP_X_FAMILIENGEWEBE_APPEARANCE="1")
        self.assertEqual(read("task",item_id=key).json()["item"]["appearance"],row["appearance"])
        self.assertEqual(read("task",self.other_full,item_id=key).status_code,404)
        self.assertEqual(read("task",item_id=key,scope="shared").status_code,404)
        shared=Task.objects.create(owner=self.mb,title="Shared synthetic",important=True)
        other=read("task",item_id=str(shared.pk)).json()["item"]["appearance"]
        self.assertEqual(other["color"],"#AB12CD")
        self.assertNotIn("configured_color",other)
        self.assertEqual(self.write_list("task","update",self.full,item_id=str(shared.pk),
            fields={"color":"#112233"}).status_code,404)
        update={"kind":"task","action":"update","operation_id":str(uuid4()),"item_id":key,
                "revision":1,"fields":{"color":"","important":False,"warning_minutes":None}}
        result=self.post(update,self.path,self.full)
        self.assertEqual(result.status_code,200,result.content)
        a=result.json()["item"]["appearance"]
        self.assertEqual((a["configured_color"],a["color"],a["important"],a["configured_warning_minutes"]),
                         ("","#12AB34",False,None))
        self.assertEqual(self.post({**update,"operation_id":str(uuid4())},self.path,self.full).status_code,409)
        for field in ({"color":"url(x)"},{"important":"true"},{"warning_minutes":True},{"warning_minutes":10081}):
            self.assertEqual(self.write_list("task","update",item_id=key,fields=field).status_code,400)
        item=Task.objects.get(pk=key)
        self.assertEqual((item.revision,item.visibility,item.color,item.important),(2,"private","",False))
        self.assertEqual(self.write_list("shopping","create",visibility="shared",
            fields={"title":"Synthetic shopping","important":True,"warning_minutes":5}).status_code,400)
        self.assertFalse(ShoppingItem.objects.exists())
        self.assertEqual(CreationReceipt.objects.count(),2)

    def test_v9_calendar_appearance_series_and_no_scope_expansion(self):
        from .models import Event
        def event(action,credential=None,**fields):
            return self.post({"kind":"event","action":action,"operation_id":str(uuid4()),**fields},
                             self.path,credential or self.full)
        fields={"title":"Synthetic event","start":"2027-01-02","frequency":"daily","repeat_count":2,
                "color":"#112233","important":True,"warning_minutes":60}
        self.assertEqual(event("create",self.calendar,visibility="private",fields=fields).status_code,400)
        r=event("create",visibility="private",fields=fields)
        self.assertEqual(r.status_code,200,r.content)
        key=r.json()["event"]["id"]
        self.assertEqual(r.json()["event"]["appearance"]["configured_color"],"#112233")
        updated=event("update",item_id=key,revision=1,fields={"color":"#445566","important":False})
        self.assertEqual(updated.status_code,200,updated.content)
        self.assertEqual(event("edit_occurrence",item_id=key,occurrence_date="2027-01-02",
                               fields={"color":"#ABCDEF"}).status_code,400)
        self.assertEqual(event("update",self.other_full,item_id=key,fields={"important":True}).status_code,404)
        row=Event.objects.get(pk=key)
        self.assertEqual((row.color,row.important,row.warning_minutes,row.frequency,row.repeat_count),
                         ("#445566",False,60,"daily",2))
        self.assertEqual(self.get(self.path,self.full).status_code,200)
        result=self.client.get(self.path,{"from":"2027-01-02","days":"7"},secure=True,
            HTTP_AUTHORIZATION=self.auth(self.full),HTTP_X_FAMILIENGEWEBE_APPEARANCE="1")
        self.assertEqual(result.status_code,200)
        self.assertTrue(all(x["appearance"]["color"]=="#445566" for x in result.json()["events"]["items"]))

    def test_v9_day_plan_appearance_combined_candidate(self):
        # This is deliberately a real HTTP regression of the already merged
        # #36 day-plan endpoint. It must run on the combined GitHub merge tree.
        from .models import Task, ShoppingItem, Event
        self.ma.display_color="#12AB34";self.ma.save(update_fields=["display_color"])
        for owner,visibility,title in ((self.ma,"private","Own"),(self.mb,"shared","Shared"),
                                      (self.mb,"private","Foreign"),(self.other,"shared","Other household")):
            Task.objects.create(owner=owner,title=title,visibility=visibility,due=date(2027,1,2),important=True)
            ShoppingItem.objects.create(owner=owner,title=title,visibility=visibility,color="#123456",important=True)
            Event.objects.create(owner=owner,title=title,visibility=visibility,
                                 start=date(2027,1,2),end=date(2027,1,3),color="#ABCDEF",important=True)
        query={"from":"2027-01-02","days":"1","plan":"day"}
        def get(scope,style):
            headers={"HTTP_AUTHORIZATION":self.auth(self.full)}
            if style:headers["HTTP_X_FAMILIENGEWEBE_APPEARANCE"]="1"
            return self.client.get(self.path,{**query,"scope":scope},secure=True,**headers)
        legacy=get("visible",False);styled=get("visible",True)
        self.assertEqual(legacy.status_code,200,legacy.content)
        self.assertEqual(styled.status_code,200,styled.content)
        for group in ("events","tasks","shopping"):
            old=legacy.json()[group]["items"]; new=styled.json()[group]["items"]
            self.assertEqual([{k:v for k,v in row.items() if k!="appearance"} for row in new],old)
            self.assertEqual({row["title"] for row in new},{"Own","Shared"})
            self.assertTrue(all(row["appearance"]["important"] for row in new))
            self.assertTrue(all("configured_color" not in row["appearance"] for row in new))
        self.assertEqual(styled.json()["unoccupied_timed_intervals"],legacy.json()["unoccupied_timed_intervals"])
        shared=get("shared",True).json()
        for group in ("events","tasks","shopping"):
            self.assertEqual({row["title"] for row in shared[group]["items"]},{"Shared"})

    def test_explicit_open_end_roundtrip(self):
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "Full", scope="personal_full")
        fields = dict(title="Offen", start="2027-01-02", start_time="14:30", open_end=True)
        create = dict(action="create", kind="event", visibility="private", operation_id=str(uuid4()))
        for value in ("true", 1, None):
            self.assertEqual(self.post(dict(create, fields=dict(fields, open_end=value)), path, full).status_code, 400)
        row = self.post(dict(create, fields=fields), path, full).json()["event"]
        self.assertTrue(row["open_end"])
        self.assertEqual(row["start_at"], row["end_at"])
        edit = dict(action="update", kind="event", item_id=row["id"])
        for incomplete in ({"end": "2027-01-03"}, {"open_end": False}):
            self.assertEqual(self.post(dict(edit, fields=incomplete, operation_id=str(uuid4())), path, full).status_code, 400)
        for changes, expected in (({"title": "Umbenannt"}, True), ({"end_time": "17:00"}, False),
                                  ({"open_end": True}, True)):
            row = self.post(dict(edit, fields=changes, operation_id=str(uuid4())), path, full).json()["event"]
            self.assertIs(row.get("open_end", False), expected)

    def test_day_plan_open_end_is_never_a_gap_or_a_collision(self):
        from datetime import datetime, timedelta, timezone
        path = reverse("calendar_assistant")
        full = issue_device(self.a, self.ma.pk, "Full", scope="personal_full")
        day = date(2027, 1, 2)
        begin = datetime(2027, 1, 2, 13, 30, tzinfo=timezone.utc)
        Event.objects.create(owner=self.ma, title="Feier", visibility="shared", start=day, end=day,
                             start_at=begin, end_at=begin + timedelta(minutes=1), zone="Europe/Berlin",
                             open_end=True)
        later = begin + timedelta(hours=2)
        Event.objects.create(owner=self.ma, title="Später", visibility="shared", start=day, end=day,
                             start_at=later, end_at=later + timedelta(hours=1), zone="Europe/Berlin")
        plan = self.get(path, full, plan="day", days="1", **{"from": day.isoformat()}).json()
        self.assertTrue(plan["events"]["items"][0]["open_end"])
        self.assertEqual(plan["unoccupied_timed_intervals"], [
            {"start_at": "2027-01-01T23:00:00Z", "end_at": "2027-01-02T13:30:00Z"}])
        self.assertEqual(plan["overlapping_timed_intervals"], [])
