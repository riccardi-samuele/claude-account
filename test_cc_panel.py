import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

import cc_panel


class PanelTests(unittest.TestCase):
    def test_status_reports_account_and_toggle_without_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            accounts = home / ".claude-accounts"
            accounts.mkdir()
            account = {"accountUuid": "id", "emailAddress": "cc@example.test"}
            (home / ".claude.json").write_text(json.dumps({"oauthAccount": account}))
            (accounts / "id.json").write_text(json.dumps({
                "uuid": "id", "account": account,
                "tokens": {"accessToken": "secret", "subscriptionType": "pro"},
            }))
            env = {**os.environ, "HOME": directory, "XDG_CONFIG_HOME": directory}

            def run(*args):
                return subprocess.check_output(
                    [sys.executable, "cc_panel.py", *args], env=env, text=True,
                )

            status = run("status")
            self.assertNotIn("secret", status)
            self.assertEqual(json.loads(status)["active"], "id")
            self.assertFalse(json.loads(status)["autoApprove"])
            run("automation", "on")
            self.assertTrue(json.loads(run("status"))["autoApprove"])
            run("automation", "off")
            self.assertFalse(json.loads(run("status"))["autoApprove"])

    def test_active_profile_appears_even_before_it_has_been_saved(self):
        with patch.object(cc_panel.account, "accounts", return_value=[
            {"uuid": "saved", "account": {"emailAddress": "old@example.test"}},
        ]), patch.object(cc_panel.account, "read_json", return_value={
            "oauthAccount": {"accountUuid": "current", "emailAddress": "new@example.test"},
        }):
            with patch.object(Path, "is_file", return_value=True):
                profiles = cc_panel.status()["profiles"]
        self.assertEqual([profile["id"] for profile in profiles], ["current", "saved"])

    def test_usage_label_distinguishes_zero_from_a_missing_limit(self):
        label = cc_panel.usage_label({"five_hour": 0, "seven_day": None})
        self.assertIn("0%", label)
        self.assertIn("7 gg  —", label)
        self.assertNotIn("7 gg  0%", label)

    def test_limits_are_collected_for_each_profile(self):
        saved = {
            "uuid": "saved", "account": {"emailAddress": "old@example.test"},
            "tokens": {"expiresAt": 10**15},
        }
        active_usage = {"five_hour": {"utilization": 13}}
        saved_usage = {"five_hour": {"utilization": 2}, "seven_day": {"utilization": 49}}
        with patch.object(cc_panel.account, "account_lock", side_effect=nullcontext), \
                patch.object(cc_panel.account, "accounts", return_value=[saved]), \
                patch.object(cc_panel.account, "active_uuid", return_value="current"), \
                patch.object(cc_panel.account, "read_json",
                             return_value={"claudeAiOauth": {"accessToken": "live", "expiresAt": 10**15}}), \
                patch.object(cc_panel.account, "api", return_value={"account": {"uuid": "current"}}), \
                patch.object(cc_panel.account, "limits",
                             side_effect=lambda profile, *_, **_options: active_usage
                             if profile["uuid"] == "current" else saved_usage):
            limits = cc_panel.usage()
        self.assertEqual(limits, {
            "current": {"five_hour": 13, "seven_day": None},
            "saved": {"five_hour": 2, "seven_day": 49},
        })

    def test_usage_does_not_assign_live_token_from_another_profile(self):
        stored = {"uuid": "current", "tokens": {"accessToken": "saved", "expiresAt": 10**15}}
        live = {"claudeAiOauth": {"accessToken": "other", "expiresAt": 10**15}}
        with patch.object(cc_panel.account, "account_lock", side_effect=nullcontext), \
                patch.object(cc_panel.account, "accounts", return_value=[stored]), \
                patch.object(cc_panel.account, "active_uuid", return_value="current"), \
                patch.object(cc_panel.account, "read_json", return_value=live), \
                patch.object(cc_panel.account, "api", return_value={"account": {"uuid": "other"}}), \
                patch.object(cc_panel.account, "limits", return_value={}) as fetch:
            cc_panel.usage()
        fetch.assert_called_once_with(stored, "current", refresh=False)
