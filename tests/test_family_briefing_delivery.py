"""Native ntfy destination validation; all topics and responses are synthetic."""
import importlib.util
import json
from urllib.error import HTTPError
from pathlib import Path
import unittest
from unittest.mock import MagicMock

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
        self.destination = {"topic": "a" * 32, "username": "family-a",
                            "token": "tk_" + "b" * 29}
        self.account = {"username": "family-a", "role": "user",
                        "reservations": [{"topic": "a" * 32, "everyone": "deny-all"}]}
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

    def test_change_delivery_acks_only_accepted_generations(self):
        from unittest.mock import patch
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
        with patch.object(delivery, "change_command", return_value=message) as command, \
                patch.object(delivery, "publish", side_effect=TimeoutError):
            self.assertEqual(delivery.deliver_changes(config), (0, 1))
            command.assert_called_once_with("1")
        with self.assertRaises(ValueError):
            delivery.deliver_changes({"1": self.destination, "2": self.destination})
        delivery.publish("a" * 32, message, opener=self.opener, destination=self.destination)
        requests = [call.args[0] for call in self.opener.open.call_args_list]
        self.assertEqual([request.get_method() for request in requests], ["GET", "POST"])
        self.assertEqual(requests[0].full_url, "https://ntfy.sh/v1/account")
        for request in requests:
            self.assertEqual(request.get_header("Authorization"), "Bearer " + self.destination["token"])
        self.assertEqual(requests[-1].get_header("X-sequence-id"), message["sequence_id"])

    def test_change_never_publishes_without_current_private_reservation(self):
        message = {**self.message, "sequence_id": "fg-" + "c" * 32}
        for account in (
            {**self.account, "username": "someone-else"},
            {**self.account, "role": "admin"},
            {**self.account, "reservations": []},
            {**self.account, "reservations": [{"topic": "d" * 32, "everyone": "deny-all"}]},
            *({**self.account, "reservations": [{"topic": self.destination["topic"], "everyone": value}]}
              for value in ("read-write", "read-only", "write-only", None)),
        ):
            with self.subTest(account=account):
                self.opener.reset_mock()
                self.opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(account).encode()
                with self.assertRaises(ValueError):
                    delivery.publish(self.destination["topic"], message, opener=self.opener,
                                     destination=self.destination)
                self.assertEqual(self.opener.open.call_count, 1)
                self.assertEqual(self.opener.open.call_args.args[0].get_method(), "GET")
        for destination in (None, {**self.destination, "token": "invalid"},
                            {**self.destination, "token": "tk_" + "b" * 30},
                            {**self.destination, "topic": "d" * 32},
                            {**self.destination, "token": "tk_" + "x" * 29 + "\r\nX: y"}):
            self.opener.reset_mock()
            with self.assertRaises(ValueError):
                delivery.publish(self.destination["topic"], message, opener=self.opener,
                                 destination=destination)
            self.opener.open.assert_not_called()

    def test_recipient_bindings_reject_legacy_or_shared_credentials(self):
        from unittest.mock import patch
        other = {"topic": "d" * 32, "username": "family-b", "token": "tk_" + "e" * 29}
        for config in ({"1": "a" * 32},
                       {"01": self.destination},
                       {"1": self.destination, "2": {**other, "username": "FAMILY-A"}},
                       {"1": self.destination, "2": {**other, "token": self.destination["token"]}},
                       {"1": self.destination, "2": {**other, "topic": self.destination["topic"]}}):
            with patch.object(delivery, "change_command") as command:
                with self.assertRaises(ValueError):
                    delivery.deliver_changes(config)
                command.assert_not_called()
        with self.assertRaises(ValueError):
            json.loads('{"1":1,"1":2}', object_pairs_hook=delivery.unique_object)

    def test_verification_checks_authenticated_and_anonymous_read_without_post(self):
        from unittest.mock import patch
        reply = self.opener.open.return_value
        for status in (401, 403, 429):
            self.opener.reset_mock()
            error = HTTPError("https://ntfy.sh/", status, "synthetic", {}, None)
            self.opener.open.side_effect = [reply, reply, error]
            if status in (401, 403):
                delivery.verify_recipients({"1": self.destination}, opener=self.opener)
            else:
                with self.assertRaises(RuntimeError):
                    delivery.verify_recipients({"1": self.destination}, opener=self.opener)
            requests = [call.args[0] for call in self.opener.open.call_args_list]
            self.assertEqual([request.get_method() for request in requests], ["GET", "GET", "GET"])
            self.assertIsNotNone(requests[1].get_header("Authorization"))
            self.assertIsNone(requests[2].get_header("Authorization"))
        self.opener.open.side_effect = None
        with self.assertRaises(RuntimeError):
            delivery.verify_recipients({"1": self.destination}, opener=self.opener)

    def test_empty_change_queue_does_not_query_provider(self):
        from unittest.mock import patch
        with patch.object(delivery, "change_command", return_value={"generations": []}), \
                patch.object(delivery, "publish") as publish:
            self.assertEqual(delivery.deliver_changes({"1": self.destination}), (0, 0))
            publish.assert_not_called()
