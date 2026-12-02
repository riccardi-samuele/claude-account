"""Small command-line bridge between the GNOME panel and CC."""

import json
import os
import subprocess
import sys
from pathlib import Path

import claude_account as account
from cc_cleanup import STATE


def status():
    config = Path(account.CONFIG)
    active = account.read_json(config).get("oauthAccount") if config.is_file() else None
    profiles = [
        {"id": saved["uuid"], "email": saved["account"]["emailAddress"]}
        for saved in account.accounts()
    ]
    return {
        "active": (active or {}).get("accountUuid"),
        "email": (active or {}).get("emailAddress"),
        "profiles": profiles,
        "autoApprove": STATE.is_file(),
    }


def usage():
    current = account.active_uuid()
    if not current:
        return "Sign in to Claude Code to see usage."
    tokens = account.read_json(account.CRED)["claudeAiOauth"]
    result = account.limits({"uuid": current, "tokens": tokens}, current)
    if isinstance(result, str):
        return result
    windows = []
    for label, key in (("5 h", "five_hour"), ("7 d", "seven_day")):
        value = (result.get(key) or {}).get("utilization")
        if value is not None:
            windows.append(f"{label} {value:g}%")
    return "Usage   " + "   ·   ".join(windows) if windows else "Usage unavailable."


def main(args):
    match args:
        case ["status"]:
            print(json.dumps(status()))
        case ["usage"]:
            print(usage())
        case ["automation", "on"]:
            STATE.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            STATE.touch(mode=0o600)
        case ["automation", "off"]:
            STATE.unlink(missing_ok=True)
        case ["switch", uuid]:
            if uuid not in {saved["uuid"] for saved in account.accounts()}:
                raise ValueError("This account is no longer saved.")
            if uuid != account.active_uuid():
                account.switch(uuid)
            print("Account switched. Restart open Claude Code sessions to use it.")
        case ["add"]:
            print(account.add_account())
            input("Press Enter to close.")
        case ["logout"]:
            current = account.active_uuid()
            if not current:
                print("There is no active account.")
            elif input("Type yes to sign out of the active account: ").strip() == "yes":
                with account.account_lock():
                    if account.active_uuid() != current or account.sync() != current:
                        raise ValueError("The active account changed. Reopen the CC menu and retry.")
                    subprocess.run(["claude", "auth", "logout"], check=True)
        case _:
            raise ValueError("Unknown CC panel command.")


if __name__ == "__main__":
    os.environ["PATH"] = str(Path.home() / ".local/bin") + os.pathsep + os.environ.get("PATH", "")
    try:
        main(sys.argv[1:])
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"CC: {error}", file=sys.stderr)
        sys.exit(1)
