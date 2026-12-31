"""Unit and regression tests for Butler intents, single-model contract, atomic binds, ASR resilience, and privacy."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from familiengewebe import butler as butler_mod
from familiengewebe.butler import (
    DEFAULT_LOCAL_MODELS, MAX_AUDIO_BYTES, SINGLE_LOCAL_MODEL,
    ButlerApiClient, ButlerEngine, ButlerRejectedError, ButlerTransportError,
    OllamaModelBackend, PublicAdviceBackend, decide_route,
    deterministic_operation_id, load_butler_config, transcribe_audio_bytes,
)
from familiengewebe.butler_intents import (
    parse_everyday_intent, resolve_clarification_followup,
)


class FakeApi:
    def __init__(self, *, fail_writes=False, reject_writes=False, receipt_committed=False,
                 fail_receipt_get=False, live_status="pending", live_pending_action=None):
        self.reads = []
        self.writes = []
        self.committed_ops = set()
        self.bound_actions = {}
        self.fail_writes = fail_writes
        self.reject_writes = reject_writes
        self.receipt_committed = receipt_committed
        self.fail_receipt_get = fail_receipt_get
        self.live_status = live_status
        self.live_pending_action = live_pending_action
        self.events = []
        self.tasks = []
        self.shopping = []
        self.audio = {}
        self.pending = []
        self.submitted = []
        self.fail_submit_once = False
        self.reject_submit_400_once = False

    def fetch_pending(self):
        out = []
        for row in self.pending:
            copy = dict(row)
            if copy["id"] in self.bound_actions:
                copy["pending_action"] = self.bound_actions[copy["id"]]
            out.append(copy)
        return out

    def bind_turn_action(self, turn_id, pending_action):
        if self.live_status not in ("pending", "confirmed", "executing"):
            raise ButlerRejectedError("HTTP 409", status_code=409)
        if turn_id in self.bound_actions:
            return {"schema_version": 1, "id": turn_id, "status": self.live_status,
                    "pending_action": self.bound_actions[turn_id], "replayed": True}
        self.bound_actions[turn_id] = pending_action
        return {"schema_version": 1, "id": turn_id, "status": self.live_status,
                "pending_action": pending_action, "replayed": False}

    def fetch_turn_detail(self, turn_id):
        bound = self.bound_actions.get(turn_id) or (
            self.live_pending_action if self.live_status in ("confirmed", "executing") else None
        )
        return {
            "schema_version": 1, "id": turn_id, "status": self.live_status,
            "pending_action": bound,
        }

    def fetch_audio(self, turn_id):
        data = self.audio[turn_id]
        if len(data) > MAX_AUDIO_BYTES:
            raise ButlerTransportError("Antwort überschreitet Größenlimit.")
        return data

    def submit_result(self, turn_id, result):
        if self.fail_submit_once:
            self.fail_submit_once = False
            raise ButlerTransportError("lost response")
        if self.reject_submit_400_once:
            self.reject_submit_400_once = False
            raise ButlerRejectedError("HTTP 400", status_code=400)
        encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 8192:
            raise ButlerRejectedError("HTTP 400", status_code=400)
        self.submitted.append((turn_id, result))
        self.pending = [t for t in self.pending if t["id"] != turn_id]
        return {"schema_version": 1, "id": turn_id, "status": result["status"]}

    def calendar_read(self, params):
        self.reads.append(params)
        if "operation_id" in params:
            if self.fail_receipt_get:
                raise ButlerTransportError("receipt GET timeout")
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

    def calendar_write_safe(self, payload, *, turn_id=None):
        op = payload["operation_id"]
        try:
            receipt_pre = self.calendar_read({"kind": payload["kind"], "operation_id": op})
        except ButlerTransportError:
            return {"status": "outcome_unknown", "operation_id": op}
        if receipt_pre["status"] == "committed":
            return {"status": "committed", "operation_id": op}
        self.writes.append(payload)
        if self.reject_writes:
            raise ButlerRejectedError("HTTP 401", status_code=401)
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
        return [SINGLE_LOCAL_MODEL] if self.available else []

    def generate(self, prompt, *, system_prompt):
        self.calls.append(prompt)
        if self.fail:
            raise ButlerTransportError("offline")
        return self.reply, SINGLE_LOCAL_MODEL


class FakePublicAdvice:
    def __init__(self, reply="Öffentliche Antwort"):
        self.reply = reply
        self.calls = []

    def generate(self, prompt):
        self.calls.append(prompt)
        return self.reply


class ButlerIntentAndRoutingTests(unittest.TestCase):
    TODAY = date(2026, 12, 31)  # Thursday -> Friday is 2027-01-01

    def test_single_local_model_contract(self):
        self.assertEqual(DEFAULT_LOCAL_MODELS, ("nabu-qwen38-q3-text-renderer35:20261124",))
        src = Path(butler_mod.__file__).read_text(encoding="utf-8")
        self.assertNotIn("nabu-qwen3-14b-q6", src)
        self.assertNotIn("qwen3.5:9b", src)
        self.assertNotIn("mistral-small", src)
        with self.assertRaises(ValueError):
            OllamaModelBackend(models=("qwen3.5:9b",))

    def test_everyday_intents_titles_dates_and_visibility_summaries(self):
        shop = parse_everyday_intent("Setz Milch auf die Einkaufsliste", today=self.TODAY)
        self.assertEqual((shop.mode, shop.kind, shop.action, shop.fields["title"]),
                         ("action", "shopping", "create", "Milch"))
        self.assertIn("Gemeinsamer Einkauf", shop.summary)

        # M14: Preserve 'für' and non-ASCII 'ß' lengths ('Straße fegen morgen')
        gift = parse_everyday_intent("Leg eine Aufgabe an: Geschenk für Oma", today=self.TODAY)
        self.assertEqual((gift.mode, gift.fields["title"]), ("action", "Geschenk für Oma"))
        self.assertIn("Gemeinsame Aufgabe", gift.summary)

        street = parse_everyday_intent("Leg eine private Aufgabe Straße fegen morgen an", today=self.TODAY)
        self.assertEqual((street.mode, street.visibility, street.fields["title"], street.fields["due"]),
                         ("action", "private", "Straße fegen", "2027-01-01"))
        self.assertIn("Private Aufgabe", street.summary)

        # Colon exempts negation word inside explicit task payload after ':'
        colon_ok = parse_everyday_intent("Aufgabe: Nichtraucher-Bescheinigung abholen", today=self.TODAY)
        self.assertEqual((colon_ok.mode, colon_ok.fields["title"]), ("action", "Nichtraucher-Bescheinigung abholen"))

        ev = parse_everyday_intent("Leg Freitag um 17 Uhr einen Termin Arzt an", today=self.TODAY)
        self.assertEqual((ev.mode, ev.kind, ev.action), ("action", "event", "create"))
        self.assertEqual(ev.fields["start"], "2027-01-01")
        self.assertEqual(ev.fields["start_time"], "17:00")
        self.assertTrue(ev.fields["open_end"])
        self.assertIn("Gemeinsamer Termin", ev.summary)

        ev_priv = parse_everyday_intent("Leg am 5.1. um 9:30 Uhr einen privaten Termin Frauenarzt an", today=self.TODAY)
        self.assertEqual((ev_priv.mode, ev_priv.visibility, ev_priv.fields["title"], ev_priv.fields["start"]),
                         ("action", "private", "Frauenarzt", "2027-01-05"))
        self.assertIn("Privater Termin", ev_priv.summary)

        # Invalid time range (18 bis 17 Uhr) rejected with clarification (M14)
        bad_range = parse_everyday_intent("Leg morgen von 18 bis 17 Uhr einen Termin Arzt an", today=self.TODAY)
        self.assertEqual(bad_range.mode, "clarify")
        self.assertIn("Endzeit", bad_range.clarification)

        # Ambiguous relative weekday ('nächsten Freitag') asks concrete dates without leaking 'nächsten'
        amb_wd = parse_everyday_intent("Leg nächsten Freitag um 17 Uhr einen Termin Arzt an", today=self.TODAY)
        self.assertEqual(amb_wd.mode, "clarify")
        self.assertEqual(amb_wd.draft["title"], "Arzt")
        self.assertIn("01.01.2027", amb_wd.clarification)
        self.assertIn("08.01.2027", amb_wd.clarification)

    def test_b1_negations_questions_and_multi_commands_never_write(self):
        # How-to question routes to model/read ('none'), never write:
        how = parse_everyday_intent("Wie kann ich morgen um 17 Uhr einen Termin Arzt anlegen?", today=self.TODAY)
        self.assertEqual(how.mode, "none")

        for phrase in (
            "Leg keinen Termin morgen um 9 Uhr Arzt an",
            "Leg morgen um 17 Uhr keinen Termin Arzt an",
            "Bitte trag morgen um 17 Uhr nicht den Termin Arzt ein",
            "Soll ich morgen um 9 Uhr einen Termin Arzt anlegen?",
            "Setz Milch nicht auf die Einkaufsliste",
            "Setze Milch und Brot auf unsere Einkaufsliste",
            "Leg morgen um 17 Uhr einen Termin Arzt an und setz Milch auf die Einkaufsliste",
            "Aufgabe Milch erledigen und Brot löschen",
            "Leg keine Aufgabe an: Steuer",
            # Clock colons are not label colons: negations after "9:30" still block.
            "Leg morgen um 9:30 Uhr keinen Termin Arzt an",
            "Leg um 9:30 Uhr morgen keinen privaten Termin Arzt an",
            "Leg am 5.1. um 9:30 Uhr einen Termin Arzt an und setz Milch auf die Einkaufsliste",
        ):
            with self.subTest(phrase=phrase):
                parsed = parse_everyday_intent(phrase, today=self.TODAY)
                self.assertNotEqual(parsed.mode, "action", (phrase, parsed))
                self.assertEqual(parsed.mode, "clarify", (phrase, parsed))

    def test_m12_bound_clarification_slot_filling(self):
        # 1. Incomplete event ('Zahnarzt irgendwann') -> clarify missing day
        p1 = parse_everyday_intent("Leg einen Termin Zahnarzt irgendwann an", today=self.TODAY)
        self.assertEqual(p1.mode, "clarify")
        self.assertEqual(p1.draft["title"], "Zahnarzt")
        # 2. Unrelated 'Milch' does NOT fill the date slot!
        self.assertIsNone(resolve_clarification_followup(p1.draft, "Milch", today=self.TODAY))
        # 3. Date + time completes the draft into an action!
        p_done = resolve_clarification_followup(p1.draft, "am 2027-01-06 von 10:00 bis 11:00", today=self.TODAY)
        self.assertIsNotNone(p_done)
        self.assertEqual((p_done.mode, p_done.kind, p_done.fields["title"], p_done.fields["start"],
                          p_done.fields["start_time"], p_done.fields["end_time"]),
                         ("action", "event", "Zahnarzt", "2027-01-06", "10:00", "11:00"))

        # Missing title -> 'Zahnarzt' completes the appointment!
        no_title = parse_everyday_intent("Leg Freitag um 17 Uhr einen Termin an", today=self.TODAY)
        self.assertEqual(no_title.mode, "clarify")
        filled = resolve_clarification_followup(no_title.draft, "Zahnarzt", today=self.TODAY)
        self.assertEqual((filled.mode, filled.fields["title"], filled.fields["start"], filled.fields["start_time"]),
                         ("action", "Zahnarzt", "2027-01-01", "17:00"))

    def test_b3_recurring_series_delete_discloses_full_series_scope(self):
        api = FakeApi()
        ev_id = str(uuid4())
        api.events = [{
            "id": ev_id, "event_id": ev_id, "title": "Müll", "revision": 1, "owned": True,
            "frequency": "weekly", "repeat_count": 10, "series_ends": "count", "start": "2027-01-01",
        }]
        engine = ButlerEngine(api, llm=FakeLLM())
        res = engine.handle_turn({"id": str(uuid4()), "status": "pending", "input_text": "Lösche den Termin Müll"},
                                 today=self.TODAY)
        self.assertEqual(res["status"], "needs_confirmation")
        self.assertIn("Terminserie", res["reply_text"])
        self.assertIn("wöchentlich", res["reply_text"])
        self.assertIn("10 Termine ab 01.01.2027", res["reply_text"])
        self.assertIn("Ganze Terminserie", res["pending_action"]["summary"])
        self.assertEqual(len(api.writes), 0)

    def test_dot3_target_binding_survives_lost_result_and_failed_receipt_never_reposts(self):
        api = FakeApi()
        id1, id2 = str(uuid4()), str(uuid4())
        tid = str(uuid4())
        api.tasks = [{"id": id1, "title": "Müll rausbringen", "revision": 1, "owned": True, "done": False}]
        api.pending = [{"id": tid, "status": "pending", "input_text": "Hake Müll rausbringen ab"}]
        api.fail_submit_once = True
        engine = ButlerEngine(api, llm=FakeLLM())
        with self.assertRaises(ButlerTransportError):
            engine.poll_once()
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(api.writes[0]["item_id"], id1)

        # Target set changes before restart (id1 now done, id2 newly open with same title!):
        api.tasks = [{"id": id2, "title": "Müll rausbringen", "revision": 1, "owned": True, "done": False}]
        # Restarted engine sees bound pending_action on turn, reconciles op1 receipt, touches ZERO second item!
        self.assertEqual(engine.poll_once(), 1)
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(api.submitted[0][1]["executed_operation_id"],
                         deterministic_operation_id(tid, "task", "completion", id1))

        # If pre-write receipt GET fails with transport error, calendar_write_safe does NOT send POST!
        blind_api = FakeApi(fail_receipt_get=True)
        blind_engine = ButlerEngine(blind_api, llm=FakeLLM())
        r_unknown = blind_engine.handle_turn(
            {"id": str(uuid4()), "status": "pending", "input_text": "Setz Milch auf die Einkaufsliste"},
            today=self.TODAY,
        )
        self.assertEqual(len(blind_api.writes), 0)
        self.assertIn("Operations-ID:", r_unknown["reply_text"])

    def test_b7_m5_m15_asr_timeout_bad_json_missing_bin_size_and_partial_text(self):
        # TimeoutExpired, missing binary, and invalid JSON all become ButlerTransportError (never crash loop!)
        with self.assertRaises(ButlerTransportError):
            transcribe_audio_bytes(
                b"audio", asr_cmd=("python3", "-c", "import time; time.sleep(2)"), timeout=0.15
            )
        with self.assertRaises(ButlerTransportError):
            transcribe_audio_bytes(b"audio", asr_cmd=("/nonexistent/asr-binary",), timeout=1)
        with self.assertRaises(ButlerTransportError):
            transcribe_audio_bytes(
                b"audio", asr_cmd=("python3", "-c", "import sys; sys.stdout.write('not-json')"), timeout=2
            )
        # Same for PublicAdviceBackend
        pub_bad = PublicAdviceBackend(cmd=("/nonexistent/openai-helper",), timeout=1)
        with self.assertRaises(ButlerTransportError):
            pub_bad.generate("Frage")

        # 1.5 MiB voice clip (> old 1 MiB limit, <= unified 2 MiB limit) succeeds; second turn also processed!
        api = FakeApi()
        t_timeout = str(uuid4())
        t_ok = str(uuid4())
        api.audio[t_timeout] = b"x" * 1024
        api.audio[t_ok] = b"y" * (1536 * 1024)
        api.pending = [
            {"id": t_timeout, "status": "pending", "input_text": "Setz Milch auf die Einkaufsliste",
             "has_audio": True, "audio_mime": "audio/webm"},
            {"id": t_ok, "status": "pending", "input_text": "",
             "has_audio": True, "audio_mime": "audio/webm"},
        ]

        def fake_asr(audio_bytes, *, mime="audio/webm"):
            if len(audio_bytes) == 1024:
                raise ButlerTransportError("Spracherkennung fehlgeschlagen (TimeoutExpired).")
            return "Setz Haferflocken auf die Einkaufsliste"

        engine = ButlerEngine(api, llm=FakeLLM(), transcriber=fake_asr)
        self.assertEqual(engine.poll_once(), 2)
        # M15: First turn had text + failed audio -> MUST NOT write 'Milch'; closed terminally as failed!
        self.assertEqual(api.submitted[0][0], t_timeout)
        self.assertEqual(api.submitted[0][1]["status"], "failed")
        # Second turn with 1.5 MiB audio succeeded cleanly!
        self.assertEqual(api.submitted[1][0], t_ok)
        self.assertEqual(api.submitted[1][1]["status"], "completed")
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(api.writes[0]["fields"]["title"], "Haferflocken")

    def test_m1_m7_created_at_anchor_and_utf8_byte_truncation(self):
        # M1: 'morgen' asked on 2026-12-29 and processed later uses created_at (2026-12-30), not wall clock!
        api = FakeApi()
        engine = ButlerEngine(api, llm=FakeLLM())
        turn = {
            "id": str(uuid4()),
            "status": "pending",
            "input_text": "Leg morgen um 10 Uhr einen Termin Zahnarzt an",
            "created_at": "2026-12-29T18:00:00+01:00",
        }
        engine.handle_turn(turn)
        self.assertEqual(api.writes[0]["fields"]["start"], "2026-12-30")

        # M7: 3,000 three-byte characters (9,000 UTF-8 bytes > 8,192 MAX_BODY) truncated cleanly & HTTP 400 closes turn!
        long_reply = "€" * 3000
        self.assertEqual(len(long_reply.encode("utf-8")), 9000)
        api_long = FakeApi()
        t_long = str(uuid4())
        api_long.pending = [{"id": t_long, "status": "pending", "input_text": "Erkläre mir ausführlich etwas"}]

        class RealSubmitWrap(FakeApi):
            def submit_result(self, turn_id, result):
                from familiengewebe.butler import MAX_REPLY_UTF8_BYTES, _truncate_utf8
                bounded = {**result, "reply_text": _truncate_utf8(result["reply_text"], MAX_REPLY_UTF8_BYTES)}
                return super().submit_result(turn_id, bounded)

        api_bounded = RealSubmitWrap()
        api_bounded.pending = [{"id": t_long, "status": "pending", "input_text": "Erkläre mir ausführlich etwas"}]
        eng_bounded = ButlerEngine(api_bounded, llm=FakeLLM(reply=long_reply))
        self.assertEqual(eng_bounded.poll_once(), 1)
        self.assertLessEqual(len(json.dumps(api_bounded.submitted[0][1], ensure_ascii=False).encode("utf-8")), 8192)

        # Even if server returns HTTP 400 once, fallback closes the turn as failed instead of looping!
        api_400 = FakeApi()
        api_400.reject_submit_400_once = True
        api_400.pending = [{"id": str(uuid4()), "status": "pending", "input_text": "Offene Frage"}]
        eng_400 = ButlerEngine(api_400, llm=FakeLLM())
        eng_400.poll_once()
        self.assertEqual(len(api_400.submitted), 1)
        self.assertEqual(api_400.submitted[0][1]["status"], "failed")

    def test_no_negative_wordlist_external_requires_explicit_clearance(self):
        d_default = decide_route("Wie viele Minuten kocht man weiche Eier?", None,
                                 local_llm_available=False, explicit_public_clearance=False,
                                 external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_default.route, "unavailable")
        d_ctx = decide_route("Wie viele Minuten kocht man weiche Eier?", {"sender": "Alex", "body": "Frühstück"},
                             local_llm_available=False, explicit_public_clearance=True,
                             external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_ctx.route, "unavailable")
        d_ok = decide_route("Wie viele Minuten kocht man weiche Eier?", None,
                            local_llm_available=False, explicit_public_clearance=True,
                            external_public_allowed=True, today=self.TODAY)
        self.assertEqual(d_ok.route, "external_public")

    def test_butler_config_reuses_private_credential_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cred_path = Path(tmp) / "butler-personal.json"
            cred_path.write_text(json.dumps({
                "origin": "https://familie.example",
                "login": "device-" + "a" * 32,
                "password": "b" * 43,
                "scope": "personal_full",
            }), encoding="utf-8")
            cred_path.chmod(0o600)
            butler_path = Path(tmp) / "butler.json"
            butler_path.write_text(json.dumps({
                "members": [{"config_file": str(cred_path), "allow_public_fallback": False}]
            }), encoding="utf-8")
            butler_path.chmod(0o600)
            entries = load_butler_config(butler_path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["origin"], "https://familie.example")
            self.assertFalse(entries[0]["allow_public_fallback"])
            client = ButlerApiClient("http://127.0.0.1:9999", entries[0]["login"], entries[0]["password"],
                                     allow_loopback_http=True)
            self.assertEqual(client.origin, "http://127.0.0.1:9999")


if __name__ == "__main__":
    unittest.main()
