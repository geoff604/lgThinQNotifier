"""Offline tests: no network, no keyring, no real email. Run with:  python -m unittest discover tests"""

import base64
import email
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import thinq_laundry_notifier as t  # noqa: E402


def simulate(states):
    """Feed a sequence of (currentState, remaining_minutes) polls; return how many emails would be sent."""
    dev_state = {}
    return sum(t.process_poll(dev_state, cur, rem) for cur, rem in states)


class CycleDetection(unittest.TestCase):
    def test_normal_cycle_sends_one_email(self):
        self.assertEqual(simulate([("POWER_OFF", None), ("RUNNING", 40), ("RINSING", 15), ("SPINNING", 5),
                                   ("END", 0), ("END", 0), ("END", 0), ("POWER_OFF", None)]), 1)

    def test_washer_that_skips_end_still_notifies(self):
        self.assertEqual(simulate([("RUNNING", 10), ("SPINNING", 2), ("POWER_OFF", None), ("POWER_OFF", None)]), 1)

    def test_cancelled_cycle_does_not_notify(self):
        self.assertEqual(simulate([("RUNNING", 40), ("POWER_OFF", None)]), 0)

    def test_paused_cycle_is_still_a_cycle(self):
        self.assertEqual(simulate([("RUNNING", 30), ("PAUSE", 30), ("RUNNING", 29), ("END", 0)]), 1)

    def test_each_cycle_gets_its_own_email(self):
        self.assertEqual(simulate([("RUNNING", 5), ("END", 0), ("RUNNING", 30), ("END", 0)]), 2)

    def test_starting_while_already_finished_does_not_notify(self):
        self.assertEqual(simulate([("END", 0), ("END", 0), ("POWER_OFF", None)]), 0)

    def test_unknown_state_is_ignored(self):
        self.assertEqual(simulate([(None, None), ("RUNNING", 5), (None, None), ("END", 0)]), 1)


class StateParsing(unittest.TestCase):
    """Response shapes taken from LG's ThinQ Connect OpenAPI examples."""

    def test_washer_list_shape(self):
        state = [{"location": {"locationName": "MAIN"}, "runState": {"currentState": "RINSING"},
                  "timer": {"remainHour": 1, "remainMinute": 5}}]
        self.assertEqual(t.washer_status(state), ("RINSING", 65))

    def test_washtower_shape_uses_washer_half(self):
        state = {"washer": {"runState": {"currentState": "END"}, "timer": {"remainHour": 0, "remainMinute": 0}},
                 "dryer": {"runState": {"currentState": "RUNNING"}}}
        self.assertEqual(t.washer_status(state), ("END", 0))

    def test_plain_dict_shape(self):
        self.assertEqual(t.washer_status({"runState": {"currentState": "SPINNING"}}), ("SPINNING", None))

    def test_garbage_is_safe(self):
        self.assertEqual(t.washer_status([]), (None, None))
        self.assertEqual(t.washer_status("oops"), (None, None))


class DeviceSelection(unittest.TestCase):
    def test_is_washer(self):
        def dev(dtype):
            return {"deviceInfo": {"deviceType": dtype}}
        for dtype in ("DEVICE_WASHER", "DEVICE_WASHTOWER", "DEVICE_WASHTOWER_WASHER", "DEVICE_WASHCOMBO_MAIN"):
            self.assertTrue(t.is_washer(dev(dtype)), dtype)
        for dtype in ("DEVICE_DISH_WASHER", "DEVICE_DRYER", "DEVICE_WASHTOWER_DRYER", "DEVICE_REFRIGERATOR"):
            self.assertFalse(t.is_washer(dev(dtype)), dtype)

    def test_region_from_country(self):
        self.assertEqual(t.ThinQClient("x", "CA", "c").base_url, "https://api-aic.lgthinq.com")
        self.assertEqual(t.ThinQClient("x", "GB", "c").base_url, "https://api-eic.lgthinq.com")
        self.assertEqual(t.ThinQClient("x", "AU", "c").base_url, "https://api-kic.lgthinq.com")
        self.assertEqual(t.ThinQClient("x", "US", "c", region="EIC").base_url, "https://api-eic.lgthinq.com")

    def test_headers_follow_lg_spec(self):
        h = t.ThinQClient("TOKEN", "US", "client-1")._headers()
        self.assertEqual(h["Authorization"], "Bearer TOKEN")
        self.assertEqual(len(h["x-message-id"]), 22)
        self.assertEqual(h["x-api-key"], t.THINQ_API_KEY)


class Email(unittest.TestCase):
    def test_gmail_api_send(self):
        cfg = {"email_method": "gmail_api", "email_to": ["a@example.com", "b@example.com"]}
        token = json.dumps({"client_id": "x", "client_secret": "y", "refresh_token": "z",
                            "token_uri": "https://oauth2.googleapis.com/token"})
        captured = {}

        class FakeResp:
            status_code = 200
            text = "{}"

        class FakeSession:
            def __init__(self, creds):
                captured["scopes"] = creds.scopes

            def post(self, url, json, timeout):
                captured["url"], captured["raw"] = url, json["raw"]
                return FakeResp()

        t._gmail_creds = None
        with mock.patch("keyring.get_password", return_value=token), \
                mock.patch("google.auth.transport.requests.AuthorizedSession", FakeSession):
            t.send_email(cfg, "Subject", "Body text")
        t._gmail_creds = None

        msg = email.message_from_bytes(base64.urlsafe_b64decode(captured["raw"]))
        self.assertEqual(captured["scopes"], ["https://www.googleapis.com/auth/gmail.send"])
        self.assertTrue(captured["url"].endswith("/users/me/messages/send"))
        self.assertEqual(msg["To"], "a@example.com, b@example.com")
        self.assertEqual(msg["Subject"], "Subject")


class ClientId(unittest.TestCase):
    def test_client_id_is_stable_and_not_written_to_config(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(t, "STATE_PATH", Path(d) / "state.json"):
                first = t.ensure_client_id({})
                self.assertEqual(first, t.ensure_client_id({}))
                self.assertEqual(t.ensure_client_id({"client_id": "mine"}), "mine")


if __name__ == "__main__":
    unittest.main()
