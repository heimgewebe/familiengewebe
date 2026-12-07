"""Synthetic tests: native calendar operations, stable replay, isolation."""
from uuid import uuid4
from datetime import date
from django.urls import reverse
from .models import Event
from .calendar_devices import issue_device, revoke_device
from .test_personal_assistant import PersonalAssistantTests


class FullCalendarTests(PersonalAssistantTests):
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
