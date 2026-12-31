"""Unit and integration tests for Butler intents, routing, privacy, and resilience."""
from datetime import date
import unittest
from uuid import uuid4

from familiengewebe.butler import (
    ButlerEngine, ButlerRejectedError, ButlerTransportError, decide_route,
    is_public_safe_prompt,
)
from familiengewebe.butler_intents import parse_everyday_intent


class FakeApi:
    def __init__(self, *, fail_writes=False, reject_writes=False, receipt_committed=False):
        self.reads = []
        self.writes = []
        self.fail_writes = fail_writes
        self.reject_writes = reject_writes
        self.receipt_committed = receipt_committed
        self.events = []
        self.tasks = []
        self.shopping = []
        self.audio = {}

    def fetch_audio(self, turn_id):
        return self.audio[turn_id]

    def calendar_read(self, params):
        self.reads.append(params)
        if "operation_id" in params:
            if self.receipt_committed:
                return {"schema_version": 1, "kind": params["kind"], "operation_id": params["operation_id"],
                        "status": "committed", "item_id": str(uuid4())}
            return {"schema_version": 1, "kind": params["kind"], "operation_id": params["operation_id"],
                    "status": "not_observed"}
        if "item_id" in params:
            for ev in self.events:
                if ev["id"] == params["item_id"]:
                    return {"schema_version": 1, "event": ev}
        if params.get("kind") == "task":
            return {"schema_version": 1, "kind": "task", "items": self.tasks, "truncated": False}
        if params.get("kind") == "shopping":
            return {"schema_version": 1, "kind": "shopping", "items": self.shopping, "truncated": False}
        return {"schema_version": 1, "events": {"items": self.events, "truncated": False}}

    def calendar_write_safe(self, payload):
        self.writes.append(payload)
        if self.reject_writes:
            raise ButlerRejectedError("HTTP 401")
        if self.fail_writes:
            receipt = self.calendar_read({"kind": payload["kind"], "operation_id": payload["operation_id"]})
            if receipt["status"] == "committed":
                return {"status": "committed", "operation_id": payload["operation_id"]}
            return {"status": "outcome_unknown", "operation_id": payload["operation_id"]}
        return {"schema_version": 1, "operation_id": payload["operation_id"], "item": {"id": str(uuid4()), "revision": 1}}


class FakeLLM:
    def __init__(self, *, available=True, reply="Lokale Antwort", fail=False):
        self.available = available
        self.reply = reply
        self.fail = fail
        self.calls = []

    def available_models(self):
        return ["nabu-qwen38-q3-text-renderer35:20261124"] if self.available else []

    def generate(self, prompt, *, system_prompt):
        self.calls.append(prompt)
        if self.fail:
            raise ButlerTransportError("offline")
        return self.reply, "nabu-qwen38-q3-text-renderer35:20261124"


class FakePublicAdvice:
    def __init__(self, reply="Öffentliche Antwort"):
        self.reply = reply
        self.calls = []

    def generate(self, prompt):
        self.calls.append(prompt)
        return self.reply


class ButlerIntentAndRoutingTests(unittest.TestCase):
    TODAY = date(2026, 12, 31)  # Thursday -> Friday is 2027-01-01

    def test_everyday_intents_and_targeted_clarifications(self):
        shop = parse_everyday_intent("Setz Milch auf die Einkaufsliste", today=self.TODAY)
        self.assertEqual((shop.mode, shop.kind, shop.action, shop.fields["title"]),
                         ("action", "shopping", "create", "Milch"))

        ev = parse_everyday_intent("Leg Freitag um 17 Uhr einen Termin Arzt an", today=self.TODAY)
        self.assertEqual((ev.mode, ev.kind, ev.action), ("action", "event", "create"))
        self.assertEqual(ev.fields["start"], "2027-01-01")
        self.assertEqual(ev.fields["start_time"], "17:00")
        self.assertTrue(ev.fields["open_end"])

        ev_iso = parse_everyday_intent("Leg am 2027-01-08 um 17 Uhr einen Termin Zahnarzt an", today=self.TODAY)
        self.assertEqual(ev_iso.fields["title"], "Zahnarzt")
        self.assertEqual(ev_iso.fields["start"], "2027-01-08")
        self.assertEqual(ev_iso.fields["start_time"], "17:00")
        self.assertTrue(ev_iso.fields["open_end"])

        # Ambiguous inputs ask targeted questions without escalating to a larger model.
        no_title = parse_everyday_intent("Leg Freitag um 17 Uhr einen Termin an", today=self.TODAY)
        self.assertEqual(no_title.mode, "clarify")
        self.assertIn("heißen", no_title.clarification)

        no_time = parse_everyday_intent("Leg Freitag einen Termin Arzt an", today=self.TODAY)
        self.assertEqual(no_time.mode, "clarify")
        self.assertIn("Uhrzeit", no_time.clarification)

        # Context-to-task requires an explicit selected message.
        no_ctx = parse_everyday_intent("Mach daraus eine Aufgabe", context_message=None, today=self.TODAY)
        self.assertEqual(no_ctx.mode, "clarify")
        with_ctx = parse_everyday_intent(
            "Mach daraus eine Aufgabe",
            context_message={"sender": "Nicole", "body": "Fahrradlicht bis Samstag prüfen"},
            today=self.TODAY,
        )
        self.assertEqual((with_ctx.mode, with_ctx.kind, with_ctx.action), ("action", "task", "create"))
        self.assertEqual(with_ctx.fields["due"], "2027-01-02")

    def test_privacy_contract_blocks_private_content_from_public_route(self):
        self.assertFalse(is_public_safe_prompt("Was kochen wir?", {"sender": "Alex", "body": "Heute Pasta?"}))
        self.assertFalse(is_public_safe_prompt("Wann ist mein nächster Termin im Kalender?", None))
        self.assertTrue(is_public_safe_prompt("Wie viele Minuten kocht man weiche Eier?", None))

        # Private question when local LLM is offline NEVER routes to external_public.
        d_priv = decide_route("Plane unser Familienwochenende mit den Kindern", None,
                              local_llm_available=False, external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_priv.route, "unavailable")

        # Pure public question MAY use external_public fallback only when explicitly enabled.
        d_pub = decide_route("Wie viele Minuten kocht man weiche Eier?", None,
                             local_llm_available=False, external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_pub.route, "external_public")

    def test_engine_executes_actions_confirms_deletions_and_handles_outages(self):
        api = FakeApi()
        api.tasks = [{"id": str(uuid4()), "title": "Steuer", "revision": 2, "owned": True, "done": False}]
        llm = FakeLLM()
        pub = FakePublicAdvice()
        engine = ButlerEngine(api, llm=llm, public_advice=pub, allow_public_fallback=True)

        # 1. Brisk execution for clear shopping add; zero LLM calls.
        r_shop = engine.handle_turn({"id": "t1", "status": "pending", "input_text": "Setz 2 Liter Milch auf die Einkaufsliste"}, today=self.TODAY)
        self.assertEqual(r_shop["status"], "completed")
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(api.writes[0]["fields"], {"quantity": "2 Liter", "title": "Milch"})
        self.assertEqual(llm.calls, [])

        # 2. Destructive delete requires explicit confirmation with locked operation_id.
        r_del = engine.handle_turn({"id": "t2", "status": "pending", "input_text": "Lösche Aufgabe Steuer"}, today=self.TODAY)
        self.assertEqual(r_del["status"], "needs_confirmation")
        self.assertEqual(len(api.writes), 1)  # not executed yet!
        locked_op = r_del["pending_action"]["payload"]["operation_id"]
        r_conf = engine.handle_turn({"id": "t2", "status": "confirmed", "pending_action": r_del["pending_action"]})
        self.assertEqual(r_conf["status"], "completed")
        self.assertEqual(r_conf["executed_operation_id"], locked_op)
        self.assertEqual(len(api.writes), 2)

        # 3. Voice turn uses local ASR and transcribes cleanly.
        api.audio["t3"] = b"audio-bytes"
        engine_asr = ButlerEngine(api, llm=llm, transcriber=lambda b, mime: "Setz Brot auf die Einkaufsliste")
        r_voice = engine_asr.handle_turn({"id": "t3", "status": "pending", "input_text": "", "has_audio": True, "audio_mime": "audio/webm"}, today=self.TODAY)
        self.assertEqual(r_voice["transcript"], "Setz Brot auf die Einkaufsliste")
        self.assertEqual(r_voice["status"], "completed")

        # 4. Uncertain write checks receipt once and reports operation_id without double-write.
        uncertain_api = FakeApi(fail_writes=True, receipt_committed=False)
        engine_unc = ButlerEngine(uncertain_api, llm=llm)
        r_unc = engine_unc.handle_turn({"id": "t4", "status": "pending", "input_text": "Setz Butter auf die Einkaufsliste"}, today=self.TODAY)
        self.assertEqual(len(uncertain_api.writes), 1)
        self.assertIn("Operations-ID:", r_unc["reply_text"])

        # 5. Revoked credential fails closed without writing.
        revoked_api = FakeApi(reject_writes=True)
        engine_rev = ButlerEngine(revoked_api, llm=llm)
        r_rev = engine_rev.handle_turn({"id": "t5", "status": "pending", "input_text": "Setz Käse auf die Einkaufsliste"}, today=self.TODAY)
        self.assertIn("abgelehnt", r_rev["reply_text"])

        # 6. Model outage keeps private content local (never sent to public advice!).
        offline_llm = FakeLLM(available=False)
        engine_off = ButlerEngine(api, llm=offline_llm, public_advice=pub, allow_public_fallback=True)
        r_priv = engine_off.handle_turn({"id": "t6", "status": "pending", "input_text": "Was sollten wir mit unserer Familie am Samstag machen?"}, today=self.TODAY)
        self.assertEqual(r_priv["route_kind"], "unavailable")
        self.assertEqual(pub.calls, [])
        # While everyday intents still work even with LLM completely offline!
        r_local = engine_off.handle_turn({"id": "t7", "status": "pending", "input_text": "Setz Äpfel auf die Einkaufsliste"}, today=self.TODAY)
        self.assertEqual(r_local["route_kind"], "local_intent")
        self.assertEqual(r_local["status"], "completed")


if __name__ == "__main__":
    unittest.main()
