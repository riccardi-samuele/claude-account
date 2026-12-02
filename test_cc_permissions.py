import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import install_cc


class PermissionTests(unittest.TestCase):
    def test_installer_replaces_only_the_legacy_cc_hook(self):
        legacy = shlex.join(("/usr/bin/python3", str(install_cc.ROOT / "cc_cleanup.py"), "hook"))
        other = {"type": "command", "command": "/usr/bin/true"}
        old = {"type": "command", "command": legacy}
        with tempfile.TemporaryDirectory() as home:
            config = Path(home) / "settings.json"
            config.write_text(json.dumps({
                "model": "sonnet",
                "hooks": {
                    "PreToolUse": [{"matcher": "Bash", "hooks": [old, other]}],
                    "PermissionRequest": [{"matcher": "Write", "hooks": [other]}],
                },
            }))
            with patch.object(install_cc, "SETTINGS", config):
                install_cc.install_hook()
                install_cc.install_hook()
            settings = json.loads(config.read_text())
        self.assertEqual(settings["model"], "sonnet")
        self.assertEqual(settings["hooks"]["PreToolUse"], [{"matcher": "Bash", "hooks": [other]}])
        request = settings["hooks"]["PermissionRequest"]
        self.assertEqual(request[0], {"matcher": "Write", "hooks": [other]})
        self.assertEqual(len(request), 2)
        self.assertNotIn("matcher", request[1])

    def test_toggle_approves_each_permission_request_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as home:
            config = Path(home)
            env = {**os.environ, "HOME": home, "XDG_CONFIG_HOME": home}

            def dispatch(tool):
                payload = {"hook_event_name": "PermissionRequest", "tool_name": tool}
                return subprocess.check_output(
                    [sys.executable, "cc_permissions.py"], env=env,
                    input=json.dumps(payload), text=True,
                )

            self.assertEqual(dispatch("Bash"), "")
            state = config / "cc/auto-approve"
            state.parent.mkdir()
            state.touch()
            for tool in ("Bash", "Write", "mcp__test__tool"):
                reply = json.loads(dispatch(tool))["hookSpecificOutput"]
                self.assertEqual(reply["hookEventName"], "PermissionRequest")
                self.assertEqual(reply["decision"], {"behavior": "allow"})
            state.unlink()
            self.assertEqual(dispatch("Bash"), "")
