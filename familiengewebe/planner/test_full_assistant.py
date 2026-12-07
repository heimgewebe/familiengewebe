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
