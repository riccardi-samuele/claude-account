import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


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
