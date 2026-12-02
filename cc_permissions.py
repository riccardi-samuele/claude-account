"""Answer Claude Code permission requests while the CC toggle is enabled."""

import json
import os
import sys
from pathlib import Path

USER_HOME = Path.home()
STATE = Path(os.environ.get("XDG_CONFIG_HOME") or USER_HOME / ".config") / "cc/auto-approve"


def main():
    if not STATE.is_file():
        return
    if json.load(sys.stdin).get("hook_event_name") == "PermissionRequest":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow"},
            },
        }))


if __name__ == "__main__":
    main()
