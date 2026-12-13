"""Native ntfy destination validation; all topics and responses are synthetic."""
import importlib.util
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
        config = {"1": "a" * 32}
        with patch.object(delivery, "change_command", side_effect=[message, {"acknowledged": True}]) as command, \
                patch.object(delivery, "publish", return_value=200) as publish:
            self.assertEqual(delivery.deliver_changes(config), (1, 0))
            publish.assert_called_once_with("a" * 32, message)
            self.assertEqual(command.call_args.args, ("1", "--ack", generation))
        with patch.object(delivery, "change_command", return_value=message) as command, \
                patch.object(delivery, "publish", side_effect=TimeoutError):
            self.assertEqual(delivery.deliver_changes(config), (0, 1))
            command.assert_called_once_with("1")
        with self.assertRaises(ValueError):
            delivery.deliver_changes({"1": "a" * 32, "2": "a" * 32})
        delivery.publish("a" * 32, message, opener=self.opener)
        self.assertEqual(self.opener.open.call_args.args[0].get_header("X-sequence-id"), message["sequence_id"])
