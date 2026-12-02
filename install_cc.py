"""Install the CC hook and desktop indicator for the current user."""

import shlex
import os
import subprocess
from pathlib import Path

from cc_cleanup import FRAMES, STATE, USER_HOME
from claude_account import read_json, write_json

ROOT = Path(__file__).resolve().parent
SETTINGS = USER_HOME / ".claude/settings.json"


def install_hook():
    shell_command = shlex.join(("/usr/bin/python3", str(ROOT / "cc_cleanup.py"), "hook"))
    settings = read_json(SETTINGS) if SETTINGS.exists() else {}
    hooks = settings.setdefault("hooks", {}).setdefault("PreToolUse", [])
    group = {
        "matcher": "Bash",
        "hooks": [
            {"type": "command", "if": rule, "command": shell_command, "timeout": 3}
            for rule in ("Bash(rm -f *)", f"Bash(*cc_cleanup.py {FRAMES.name})")
        ],
    }
    if group not in hooks:
        hooks.append(group)
        write_json(str(SETTINGS), settings)


def install_panel():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or USER_HOME / ".config")
    units = config / "systemd/user"
    units.mkdir(parents=True, exist_ok=True)
    STATE.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    (USER_HOME / ".claude-accounts").mkdir(mode=0o700, exist_ok=True)
    unit = units / "cc-panel.service"
    unit.write_text(
        "[Unit]\n"
        "Description=CC desktop indicator\n"
        "PartOf=graphical-session.target\n"
        "[Service]\n"
        f'ExecStart=/usr/bin/python3 "{ROOT / "cc_tray.py"}"\n'
        "Restart=on-failure\n"
        "[Install]\n"
        "WantedBy=graphical-session.target\n",
        encoding="utf-8",
    )
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "cc-panel.service"], check=True)
    subprocess.run(["systemctl", "--user", "restart", "cc-panel.service"], check=True)


if __name__ == "__main__":
    install_hook()
    install_panel()
