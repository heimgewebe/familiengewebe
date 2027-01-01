"""Native ntfy destination validation; all topics and responses are synthetic."""
import importlib.util
import json
from urllib.error import HTTPError
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    "family_briefing_delivery",
    Path(__file__).resolve().parents[1] / "deploy" / "family-briefing.py",
)
delivery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(delivery)


class BriefingDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.opener = MagicMock()
        self.opener.open.return_value.__enter__.return_value.status = 200
        self.destination = {"topic": "a" * 32, "username": "family-send-1",
                            "token": "tk_" + "b" * 29}
        self.account = {"username": "family-send-1", "role": "user"}
        self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(self.account).encode()
        self.message = {
            "title": "Familiengewebe: Morgenbriefing",
            "body": "Heute: 0 Termine.",
            "click": "https://family.example.invalid/?briefing_date=2027-01-02",
        }

    def test_long_ntfy_topic_with_supported_separators(self):
        for topic in ("ct-alert-" + "a" * 32, "family_" + "b" * 32, "c" * 32, "d" * 64):
            with self.subTest(topic=topic):
                self.assertEqual(delivery.publish(topic, self.message, opener=self.opener), 200)
                request = self.opener.open.call_args.args[0]
                self.assertEqual(request.full_url, "https://ntfy.sh/" + topic)
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.data, self.message["body"].encode())

    def test_reject_invalid_topic_before_network(self):
        for topic in ("a" * 31, "a" * 65, "https://ntfy.sh/" + "a" * 32,
                      "a" * 32 + "/x", "a" * 32 + "?x", "a" * 32 + "\n",
                      "a" * 32 + " ", "ä" * 32):
            with self.subTest(topic=topic):
                with self.assertRaises(ValueError):
                    delivery.publish(topic, self.message, opener=self.opener)
        self.opener.open.assert_not_called()

    @patch.object(delivery, "require_sender_account", new=lambda *_: None)
    def test_change_delivery_acks_only_accepted_generations(self):
        from uuid import uuid4
        generation = str(uuid4())
        message = {"generations": [generation], "sequence_id": "fg-" + "a" * 32,
                   "title": "Familiengewebe", "body": "Es gibt neue Änderungen. Familiengewebe öffnen.",
                   "click": "https://family.example.invalid/"}
        config = {"1": self.destination}
        with patch.object(delivery, "change_command", side_effect=[message, {"acknowledged": True}]) as command, \
                patch.object(delivery, "publish", return_value=200) as publish:
            self.assertEqual(delivery.deliver_changes(config), (1, 0))
            publish.assert_called_once_with("a" * 32, message, destination=self.destination)
            self.assertEqual(command.call_args.args, ("1", "--ack", generation))
        # Four concurrent change categories (events, tasks, shopping, chat) must deliver and ack all 4 (B8).
        gens4 = [str(uuid4()) for _ in range(4)]
        msg4 = {**message, "generations": gens4}
        with patch.object(delivery, "change_command", side_effect=[msg4, {"acknowledged": True}]) as command4, \
                patch.object(delivery, "publish", return_value=200) as publish4:
            self.assertEqual(delivery.deliver_changes(config), (1, 0))
            publish4.assert_called_once_with("a" * 32, msg4, destination=self.destination)
            self.assertEqual(
                command4.call_args.args,
                ("1", "--ack", gens4[0], "--ack", gens4[1], "--ack", gens4[2], "--ack", gens4[3]),
            )
        # Five generations remain rejected.
        msg5 = {**message, "generations": [str(uuid4()) for _ in range(5)]}
        with patch.object(delivery, "change_command", return_value=msg5), \
                patch.object(delivery, "publish", return_value=200) as publish5:
            self.assertEqual(delivery.deliver_changes(config), (0, 1))
            publish5.assert_not_called()
        with patch.object(delivery, "change_command", return_value=message) as command, \
                patch.object(delivery, "publish", side_effect=TimeoutError):
            self.assertEqual(delivery.deliver_changes(config), (0, 1))
            command.assert_called_once_with("1", "--claim-reminders")
        with self.assertRaises(ValueError):
            delivery.deliver_changes({"1": self.destination, "2": self.destination})
        delivery.publish("a" * 32, message, opener=self.opener, destination=self.destination)
        request = self.opener.open.call_args.args[0]
        self.assertEqual(self.opener.open.call_count, 1)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "http://127.0.0.1:18084/" + self.destination["topic"])
        self.assertEqual(request.get_header("Authorization"), "Bearer " + self.destination["token"])
        self.assertEqual(request.get_header("X-sequence-id"), message["sequence_id"])

    @patch.object(delivery, "require_sender_account", new=lambda *_: None)
    def test_detailed_changes_are_only_delivered_to_private_broker(self):
        from uuid import uuid4
        gen = str(uuid4())
        message = {"title": "Familiengewebe", "sequence_id": "fg-" + "a" * 32,
                   "generations": [gen], "click": "https://family.example.invalid/",
                   "body": "Änderungen:\nEinkaufsartikel hinzugefügt: Milch\nFamiliengewebe öffnen."}
        with patch.object(delivery, "change_command", side_effect=[message, {"acknowledged": True}]) as command, \
                patch.object(delivery, "build_opener", return_value=self.opener):
            self.assertEqual(delivery.deliver_changes({"1": self.destination}), (1, 0))
            self.assertEqual(command.call_args.args, ("1", "--ack", gen))
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:18084/" + self.destination["topic"])
        self.assertIn("Milch", request.data.decode())
        for invalid in ("Private", "Änderungen:\n" + "x" * 2048 + "\nFamiliengewebe öffnen.",
                        "Änderungen:\nZ\x00\nFamiliengewebe öffnen."):
            with patch.object(delivery, "change_command", return_value=message | {"body": invalid}), \
                    patch.object(delivery, "publish") as publish:
                self.assertEqual(delivery.deliver_changes({"1": self.destination}), (0, 1))
                publish.assert_not_called()

    @patch.object(delivery, "require_sender_account", new=lambda *_: None)
    def test_claimed_reminder_without_change_ack(self):
        message = {"title": "Familiengewebe", "body": "Erinnerung. Familiengewebe öffnen.",
                   "sequence_id": "fg-" + "a" * 32, "generations": [],
                   "click": "https://family.example.invalid/"}
        with patch.object(delivery, "change_command", return_value=message) as command, \
                patch.object(delivery, "publish") as publish:
            self.assertEqual(delivery.deliver_changes({"1": self.destination}), (1, 0))
            command.assert_called_once_with("1", "--claim-reminders")
            publish.assert_called_once_with("a" * 32, message, destination=self.destination)
            publish.reset_mock()
            command.reset_mock()
            self.assertEqual(delivery.deliver_changes({"1": self.destination}, dry_run=True), (0, 0))
            command.assert_called_once_with("1")
            publish.assert_not_called()
            message["body"] = "Private"
            self.assertEqual(delivery.deliver_changes({"1": self.destination}), (0, 1))
            publish.assert_not_called()

    def test_unreachable_or_rejected_sender_claims_nothing(self):
        other = {"topic": "d" * 32, "username": "family-send-2", "token": "tk_" + "e" * 29}
        rejected = HTTPError("http://127.0.0.1:18084/", 401, "synthetic", {}, None)
        self.opener.open.side_effect = [rejected, self.opener.open.return_value]
        self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(
            {"username": "family-send-2", "role": "user"}).encode()
        with patch.object(delivery, "build_opener", return_value=self.opener), \
                patch.object(delivery, "change_command", return_value={"generations": []}) as command:
            self.assertEqual(delivery.deliver_changes({"1": self.destination, "2": other}), (0, 1))
        command.assert_called_once_with("2", "--claim-reminders")

    def test_private_briefing_only_for_members_who_chose_it(self):
        config = {str(n): {"topic": letter * 32, "username": f"family-send-{n}", "token": "tk_" + letter * 29,
                           "briefing": chosen} for n, letter, chosen in
                  ((1, "a", True), (2, "b", True), (3, "c", False), (4, "d", True))}
        with patch.object(delivery, "render", side_effect=[RuntimeError("synthetic"), self.message]) as render, \
                patch.object(delivery, "build_opener", return_value=self.opener):
            self.assertEqual(delivery.deliver_private_briefings(config, "morning", "1"), (1, 1))
        self.assertEqual([call.args for call in render.call_args_list], [("2", "morning"), ("4", "morning")])
        self.assertEqual(self.opener.open.call_count, 1)
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:18084/" + "d" * 32)
        self.assertEqual(request.get_header("Authorization"), "Bearer tk_" + "d" * 29)
        with patch.object(delivery, "render") as render:
            self.assertEqual(delivery.deliver_private_briefings({}, "morning", "1"), (0, 0))
            with self.assertRaises(ValueError):
                delivery.deliver_private_briefings({"2": config["2"] | {"briefing": "yes"}}, "morning", "1")
            render.assert_not_called()

    def test_first_and_private_briefings_do_not_silence_each_other(self):
        import tempfile
        second = {"topic": "d" * 32, "username": "family-send-2", "token": "tk_" + "e" * 29, "briefing": True}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "member-id").write_text("1")
            (root / "ntfy-topic").write_text("p" * 32)
            for recipients, public_fails, posts, code in (
                    (None, False, 1, 0), ("{}", False, 1, 0),
                    (json.dumps({"1": self.destination, "2": second}), False, 2, 0),
                    (json.dumps({"1": self.destination, "2": second}), True, 2, 1), ("broken", False, 1, 1)):
                if recipients is not None:
                    (root / "recipients").write_text(recipients)
                seen = []

                def publish(topic, message, *, destination=None, seen=seen, fails=public_fails):
                    seen.append((topic, destination))
                    if fails and destination is None:
                        raise TimeoutError
                    return 200
                with self.subTest(recipients=recipients, public_fails=public_fails), \
                        patch.dict("os.environ", CREDENTIALS_DIRECTORY=directory), \
                        patch("sys.argv", ["family-briefing.py", "morning"]), patch("builtins.print"), \
                        patch.object(delivery, "render", return_value=self.message), \
                        patch.object(delivery, "publish", publish):
                    self.assertEqual(delivery.main(), code)
                    self.assertEqual(len(seen), posts)
                    self.assertEqual(seen[0], ("p" * 32, None))

    def test_invalid_change_never_reaches_network(self):
        message = {**self.message, "sequence_id": "fg-" + "c" * 32}
        for destination in (None, {**self.destination, "token": "invalid"},
                            {**self.destination, "token": "tk_" + "b" * 30},
                            {**self.destination, "topic": "d" * 32},
                            {**self.destination, "token": "tk_" + "x" * 29 + "\r\nX: y"}):
            self.opener.reset_mock()
            with self.assertRaises(ValueError):
                delivery.publish(self.destination["topic"], message, opener=self.opener,
                                 destination=destination)
            self.opener.open.assert_not_called()
        delivery.publish(self.destination["topic"], self.message, opener=self.opener)
        request = self.opener.open.call_args.args[0]
        self.assertTrue(request.full_url.startswith("https://ntfy.sh/"))
        self.assertIsNone(request.get_header("Authorization"))

    def test_recipient_bindings_reject_legacy_or_shared_credentials(self):
        other = {"topic": "d" * 32, "username": "family-send-2", "token": "tk_" + "e" * 29}
        for config in ({"1": "a" * 32},
                       {"01": self.destination},
                       {"2": self.destination},
                       {"1": self.destination, "2": {**other, "username": "family-send-1"}},
                       {"1": self.destination, "2": {**other, "token": self.destination["token"]}},
                       {"1": self.destination, "2": {**other, "topic": self.destination["topic"]}}):
            with patch.object(delivery, "change_command") as command:
                with self.assertRaises(ValueError):
                    delivery.deliver_changes(config)
                command.assert_not_called()
        with self.assertRaises(ValueError):
            json.loads('{"1":1,"1":2}', object_pairs_hook=delivery.unique_object)

    def test_verification_checks_local_identity_and_denied_reads_without_post(self):
        reply = self.opener.open.return_value
        for status in (401, 403, 429):
            self.opener.reset_mock()
            responses = [reply, HTTPError("http://127.0.0.1:18084/", status,
                                          "synthetic", {}, None)]
            if status in (401, 403):
                responses.append(HTTPError("http://127.0.0.1:18084/", status,
                                           "synthetic", {}, None))
            self.opener.open.side_effect = responses
            if status in (401, 403):
                delivery.verify_recipients({"1": self.destination}, opener=self.opener)
                requests = [call.args[0] for call in self.opener.open.call_args_list]
                self.assertEqual([request.get_method() for request in requests], ["GET", "GET", "GET"])
                self.assertTrue(all(request.full_url.startswith("http://127.0.0.1:18084/")
                                    for request in requests))
                self.assertIsNotNone(requests[1].get_header("Authorization"))
                self.assertIsNone(requests[2].get_header("Authorization"))
            else:
                with self.assertRaises(RuntimeError):
                    delivery.verify_recipients({"1": self.destination}, opener=self.opener)
        self.opener.open.side_effect = None
        with self.assertRaises(RuntimeError):
            delivery.verify_recipients({"1": self.destination}, opener=self.opener)
        for account in ({**self.account, "username": "wrong"}, {**self.account, "role": "admin"}):
            self.opener.reset_mock()
            reply.__enter__.return_value.read.return_value = json.dumps(account).encode()
            with self.assertRaises(ValueError):
                delivery.verify_recipients({"1": self.destination}, opener=self.opener)
            self.assertEqual(self.opener.open.call_count, 1)

    def test_empty_change_queue_only_checks_the_local_account(self):
        with patch.object(delivery, "build_opener", return_value=self.opener), \
                patch.object(delivery, "change_command", return_value={"generations": []}), \
                patch.object(delivery, "publish") as publish:
            self.assertEqual(delivery.deliver_changes({"1": self.destination}), (0, 0))
            publish.assert_not_called()
        request = self.opener.open.call_args.args[0]
        self.assertEqual((self.opener.open.call_count, request.get_method(), request.full_url),
                         (1, "GET", "http://127.0.0.1:18084/v1/account"))
