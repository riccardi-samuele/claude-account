"""Small command-line bridge between the GNOME panel and CC."""

import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import claude_account as account
from cc_permissions import STATE


def status():
    config = Path(account.CONFIG)
    active = account.read_json(config).get("oauthAccount") if config.is_file() else None
    profiles = [
        {"id": saved["uuid"], "email": saved["account"]["emailAddress"]}
        for saved in account.accounts()
    ]
    current = (active or {}).get("accountUuid")
    email = (active or {}).get("emailAddress")
    if current and email:
        profiles = [{"id": current, "email": email}] + [
            profile for profile in profiles if profile["id"] != current
        ]
    return {"active": current, "email": email, "profiles": profiles,
            "autoApprove": STATE.is_file()}


WINDOWS = (("5 h", "five_hour"), ("7 gg", "seven_day"))


def usage_label(values):
    parts = []
    for label, key in WINDOWS:
        percent = values.get(key)
        if percent is None:
            parts.append(f"{label}  —")
            continue
        filled = round(max(0, min(percent, 100)) * 6 / 100)
        bar = "▰" * filled + "▱" * (6 - filled)
        parts.append(f"{label}  {bar}  {percent:.0f}%")
    return "    ·    ".join(parts)


def usage():
    with account.account_lock():
        current = account.active_uuid()
        profiles = {saved["uuid"]: saved for saved in account.accounts()}
        if current:
            try:
                tokens = account.read_json(account.CRED).get("claudeAiOauth", {})
            except FileNotFoundError:
                tokens = {}
    if current:
        saved = profiles.setdefault(current, {"uuid": current, "tokens": {}})
        token = tokens.get("accessToken")
        # A session left open after a switch can write another profile's token.
        if token and tokens.get("expiresAt", 0) > account.now_ms():
            if token == saved["tokens"].get("accessToken"):
                profiles[current] = {"uuid": current, "tokens": tokens}
            else:
                try:
                    owner = account.api(account.API + "profile", token)["account"]["uuid"]
                except (OSError, KeyError, ValueError):
                    owner = None
                if owner == current:
                    profiles[current] = {"uuid": current, "tokens": tokens}

    def fetch(profile, refresh=False):
        uuid = profile["uuid"]
        if refresh:
            # Refreshing rotates the token. Hold the same lock as account switching.
            try:
                with account.account_lock():
                    saved = account.load(uuid)
                    if not saved or account.active_uuid() != current:
                        return uuid, {}
                    result = account.limits(saved, current)
            except (OSError, RuntimeError):
                return uuid, {}
        else:
            result = account.limits(profile, current, refresh=False)
        if not isinstance(result, dict):
            return uuid, {}
        windows = {}
        for _, key in WINDOWS:
            value = (result.get(key) or {}).get("utilization")
            windows[key] = value if isinstance(value, (int, float)) and math.isfinite(value) else None
        return uuid, windows

    expired = []
    ready = []
    for profile in profiles.values():
        if profile["uuid"] != current and profile["tokens"].get("expiresAt", 0) <= account.now_ms() + 60_000:
            expired.append(profile)
        else:
            ready.append(profile)
    with ThreadPoolExecutor(max_workers=4) as pool:
        running = pool.map(fetch, ready)
        results = dict(fetch(profile, refresh=True) for profile in expired)
        results.update(running)
    return results


def main(args):
    match args:
        case ["status"]:
            print(json.dumps(status()))
        case ["usage"]:
            print(json.dumps(usage()))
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
