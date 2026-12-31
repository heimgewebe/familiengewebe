"""Unit and regression tests for Butler intents, deterministic IDs, cancel, delivery loss, and privacy."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from familiengewebe.butler import (
    ButlerEngine, ButlerRejectedError, ButlerTransportError, decide_route,
    deterministic_operation_id, load_butler_config,
)
from familiengewebe.butler_intents import parse_everyday_intent


class FakeApi:
    def __init__(self, *, fail_writes=False, reject_writes=False, receipt_committed=False,
                 live_status="pending", live_pending_action=None):
        self.reads = []
        self.writes = []
        self.committed_ops = set()
        self.fail_writes = fail_writes
        self.reject_writes = reject_writes
        self.receipt_committed = receipt_committed
        self.live_status = live_status
        self.live_pending_action = live_pending_action
        self.events = []
        self.tasks = []
        self.shopping = []
        self.audio = {}
        self.pending = []
        self.submitted = []
        self.fail_submit_once = False

    def fetch_pending(self):
        return list(self.pending)

    def fetch_turn_detail(self, turn_id):
        return {
            "schema_version": 1, "id": turn_id, "status": self.live_status,
            "pending_action": self.live_pending_action if self.live_status == "confirmed" else None,
        }

    def fetch_audio(self, turn_id):
        return self.audio[turn_id]

    def submit_result(self, turn_id, result):
        if self.fail_submit_once:
            self.fail_submit_once = False
            raise ButlerTransportError("lost response")
        self.submitted.append((turn_id, result))
        self.pending = [t for t in self.pending if t["id"] != turn_id]
        return {"schema_version": 1, "id": turn_id, "status": result["status"]}

    def calendar_read(self, params):
        self.reads.append(params)
        if "operation_id" in params:
            op = params["operation_id"]
            if self.receipt_committed or op in self.committed_ops:
                return {"schema_version": 1, "kind": params["kind"], "operation_id": op,
                        "status": "committed", "item_id": str(uuid4())}
            return {"schema_version": 1, "kind": params["kind"], "operation_id": op,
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
        op = payload["operation_id"]
        # Mirror real ButlerApiClient: pre-check receipt before POST!
        if self.calendar_read({"kind": payload["kind"], "operation_id": op})["status"] == "committed":
            return {"status": "committed", "operation_id": op}
        self.writes.append(payload)
        if self.reject_writes:
            raise ButlerRejectedError("HTTP 401")
        if self.fail_writes:
            receipt = self.calendar_read({"kind": payload["kind"], "operation_id": op})
            if receipt["status"] == "committed":
                return {"status": "committed", "operation_id": op}
            return {"status": "outcome_unknown", "operation_id": op}
        self.committed_ops.add(op)
        return {"schema_version": 1, "operation_id": op, "item": {"id": str(uuid4()), "revision": 1}}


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

        no_title = parse_everyday_intent("Leg Freitag um 17 Uhr einen Termin an", today=self.TODAY)
        self.assertEqual(no_title.mode, "clarify")
        self.assertIn("heißen", no_title.clarification)

        no_time = parse_everyday_intent("Leg Freitag einen Termin Arzt an", today=self.TODAY)
        self.assertEqual(no_time.mode, "clarify")
        self.assertIn("Uhrzeit", no_time.clarification)

        no_ctx = parse_everyday_intent("Mach daraus eine Aufgabe", context_message=None, today=self.TODAY)
        self.assertEqual(no_ctx.mode, "clarify")
        with_ctx = parse_everyday_intent(
            "Mach daraus eine Aufgabe",
            context_message={"sender": "Nicole", "body": "Fahrradlicht bis Samstag prüfen"},
            today=self.TODAY,
        )
        self.assertEqual((with_ctx.mode, with_ctx.kind, with_ctx.action), ("action", "task", "create"))
        self.assertEqual(with_ctx.fields["due"], "2027-01-02")

    def test_no_negative_wordlist_external_requires_explicit_clearance(self):
        # Even a purely general public question NEVER routes externally without explicit per-turn clearance!
        d_default = decide_route("Wie viele Minuten kocht man weiche Eier?", None,
                                 local_llm_available=False, explicit_public_clearance=False,
                                 external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_default.route, "unavailable")

        # Chat context ALWAYS blocks external routing even if explicit_public_clearance=True!
        d_ctx = decide_route("Wie viele Minuten kocht man weiche Eier?", {"sender": "Alex", "body": "Frühstück"},
                             local_llm_available=False, explicit_public_clearance=True,
                             external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_ctx.route, "unavailable")

        # Only explicit per-turn clearance + zero context + operator allowance permits external_public.
        d_ok = decide_route("Wie viele Minuten kocht man weiche Eier?", None,
                            local_llm_available=False, explicit_public_clearance=True,
                            external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_ok.route, "external_public")

    def test_deterministic_operation_id_delivery_loss_and_cancel_before_write(self):
        tid = str(uuid4())
        op1 = deterministic_operation_id(tid, "shopping", "create", "Milch")
        op2 = deterministic_operation_id(tid, "shopping", "create", "Milch")
        op_other = deterministic_operation_id(tid, "task", "create", "Milch")
        self.assertEqual(op1, op2)
        self.assertNotEqual(op1, op_other)

        # Delivery loss after write: worker crashes when posting /result/, restarts and re-polls turn.
        api = FakeApi()
        api.pending = [{"id": tid, "status": "pending", "input_text": "Setz Milch auf die Einkaufsliste"}]
        api.fail_submit_once = True
        engine = ButlerEngine(api, llm=FakeLLM())
        with self.assertRaises(ButlerTransportError):
            engine.poll_once()
        self.assertEqual(len(api.writes), 1)  # First run wrote once.

        # Second poll after restart derives identical operation_id, observes receipt committed, ZERO second write!
        self.assertEqual(engine.poll_once(), 1)
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(api.submitted[0][1]["executed_operation_id"], op1)
        self.assertIn("Bereits registriert", api.submitted[0][1]["reply_text"])

        # Cancel before write (pending turn cancelled concurrently) -> aborts before writing!
        cancel_api = FakeApi(live_status="cancelled")
        cancel_engine = ButlerEngine(cancel_api, llm=FakeLLM())
        res = cancel_engine.handle_turn({"id": str(uuid4()), "status": "pending",
                                         "input_text": "Setz Butter auf die Einkaufsliste"}, today=self.TODAY)
        self.assertIsNone(res)
        self.assertEqual(len(cancel_api.writes), 0)

        # Cancel before confirmed delete execution -> aborts before writing!
        del_turn_id = str(uuid4())
        task_id = str(uuid4())
        del_op = deterministic_operation_id(del_turn_id, "task", "remove", task_id)
        pending_action = {
            "summary": "Aufgabe löschen",
            "payload": {"kind": "task", "action": "remove", "operation_id": del_op, "item_id": task_id, "revision": 2},
        }
        cancel_conf_api = FakeApi(live_status="cancelled", live_pending_action=pending_action)
        cancel_conf_engine = ButlerEngine(cancel_conf_api, llm=FakeLLM())
        self.assertIsNone(cancel_conf_engine.handle_turn({
            "id": del_turn_id, "status": "confirmed", "pending_action": pending_action,
        }))
        self.assertEqual(len(cancel_conf_api.writes), 0)

    def test_engine_confirm_voice_uncertain_revoked_and_outage(self):
        api = FakeApi()
        task_id = str(uuid4())
        api.tasks = [{"id": task_id, "title": "Steuer", "revision": 2, "owned": True, "done": False}]
        llm = FakeLLM()
        pub = FakePublicAdvice()
        engine = ButlerEngine(api, llm=llm, public_advice=pub, allow_public_fallback=True)

        # Confirmed deletion executes with deterministic operation_id after live status verification.
        tid = str(uuid4())
        r_del = engine.handle_turn({"id": tid, "status": "pending", "input_text": "Lösche Aufgabe Steuer"}, today=self.TODAY)
        self.assertEqual(r_del["status"], "needs_confirmation")
        self.assertEqual(len(api.writes), 0)
        expected_op = deterministic_operation_id(tid, "task", "remove", task_id)
        self.assertEqual(r_del["pending_action"]["payload"]["operation_id"], expected_op)
        api.live_status = "confirmed"
        api.live_pending_action = r_del["pending_action"]
        r_conf = engine.handle_turn({"id": tid, "status": "confirmed", "pending_action": r_del["pending_action"]})
        self.assertEqual(r_conf["status"], "completed")
        self.assertEqual(r_conf["executed_operation_id"], expected_op)

        # Voice turn uses local ASR and stays local.
        v_id = str(uuid4())
        api.live_status = "pending"
        api.audio[v_id] = b"audio-bytes"
        engine_asr = ButlerEngine(api, llm=llm, transcriber=lambda b, mime: "Setz Brot auf die Einkaufsliste")
        r_voice = engine_asr.handle_turn({"id": v_id, "status": "pending", "input_text": "",
                                          "has_audio": True, "audio_mime": "audio/webm"}, today=self.TODAY)
        self.assertEqual(r_voice["transcript"], "Setz Brot auf die Einkaufsliste")
        self.assertEqual(r_voice["status"], "completed")

        # Uncertain write checks receipt once and reports operation_id without retrying POST.
        uncertain_api = FakeApi(fail_writes=True, receipt_committed=False)
        engine_unc = ButlerEngine(uncertain_api, llm=llm)
        r_unc = engine_unc.handle_turn({"id": str(uuid4()), "status": "pending",
                                        "input_text": "Setz Butter auf die Einkaufsliste"}, today=self.TODAY)
        self.assertEqual(len(uncertain_api.writes), 1)
        self.assertIn("Operations-ID:", r_unc["reply_text"])

        # Revoked credential fails closed.
        revoked_api = FakeApi(reject_writes=True)
        engine_rev = ButlerEngine(revoked_api, llm=llm)
        r_rev = engine_rev.handle_turn({"id": str(uuid4()), "status": "pending",
                                        "input_text": "Setz Käse auf die Einkaufsliste"}, today=self.TODAY)
        self.assertIn("abgelehnt", r_rev["reply_text"])

        # Offline local LLM never calls public route without explicit per-turn clearance.
        offline_llm = FakeLLM(available=False)
        engine_off = ButlerEngine(api, llm=offline_llm, public_advice=pub, allow_public_fallback=True)
        r_no_pub = engine_off.handle_turn({"id": str(uuid4()), "status": "pending",
                                           "input_text": "Wie viele Minuten kocht man weiche Eier?"}, today=self.TODAY)
        self.assertEqual(r_no_pub["route_kind"], "unavailable")
        self.assertEqual(pub.calls, [])

        # With explicit per-turn clearance and zero context, minimized question uses public route.
        r_pub = engine_off.handle_turn({"id": str(uuid4()), "status": "pending",
                                        "input_text": "Wie viele Minuten kocht man weiche Eier?",
                                        "allow_external_public": True}, today=self.TODAY)
        self.assertEqual(r_pub["route_kind"], "external_public")
        self.assertEqual(pub.calls, ["Wie viele Minuten kocht man weiche Eier?"])

    def test_butler_config_reuses_private_mcp_credential_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            mcp_path = Path(tmp) / "mcp-personal.json"
            mcp_path.write_text(json.dumps({
                "origin": "https://familie.example",
                "login": "device-" + "a" * 32,
                "password": "b" * 43,
                "scope": "personal_full",
            }), encoding="utf-8")
            mcp_path.chmod(0o600)
            butler_path = Path(tmp) / "butler.json"
            butler_path.write_text(json.dumps({
                "members": [{"config_file": str(mcp_path), "allow_public_fallback": False}]
            }), encoding="utf-8")
            butler_path.chmod(0o600)
            entries = load_butler_config(butler_path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["origin"], "https://familie.example")
            self.assertFalse(entries[0]["allow_public_fallback"])


if __name__ == "__main__":
    unittest.main()
