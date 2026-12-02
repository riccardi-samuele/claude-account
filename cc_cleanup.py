"""Approve the standalone cleanup of one known generated-frame directory."""

import json
import os
import re
import shlex
import sys
from pathlib import Path

USER_HOME = Path.home()
PROJECT = USER_HOME / "think-in-lines-explains"
FRAMES = PROJECT / "research/54_explanation_acts/e1b_frames"
STATE = Path(os.environ.get("XDG_CONFIG_HOME") or USER_HOME / ".config") / "cc/auto-approve"
COMMAND = shlex.join(("/usr/bin/python3", str(Path(__file__).resolve()), FRAMES.name))
ASSIGNMENT = re.compile(
    r"""(?:^|[;&\n])\s*(?P<var>[A-Za-z_]\w*)=(?P<quote>["']?)"""
    + re.escape(str(FRAMES)) + r"(?P=quote)\s*;"
)


def decision(command, cwd, enabled):
    if not enabled or not Path(cwd).is_relative_to(PROJECT) or ".." in Path(cwd).parts:
        return None

    literal = shlex.quote(str(FRAMES)) + "/*.png"
    if command in (COMMAND, f"rm -f -- {literal}", f"rm -f {literal}"):
        return {
            "permissionDecision": "allow",
            "permissionDecisionReason": "CC approved cleanup of generated e1b PNG frames.",
            "updatedInput": {"command": COMMAND},
        }

    assignment = ASSIGNMENT.search(command)
    if assignment:
        variable = re.escape(assignment["var"])
        expansion = rf"\$(?:{variable}|\{{{variable}\}})"
        target = rf'(?:"{expansion}"|{expansion})/\*\.png'
        cleanup = rf"^\s*rm\s+-f\s+(?:--\s+)?{target}\s*(?:[;&\n]|$)"
        if re.match(cleanup, command[assignment.end():]):
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"Run {COMMAND} as a standalone Bash call, then retry the "
                    "remaining work separately without the rm command."
                ),
            }
    return None


def clear_frames(root, relative):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, flags)
    count = 0
    try:
        for component in relative.parts:
            child = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.endswith(".png"):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        os.unlink(entry.name, dir_fd=directory)
                        count += 1
                except FileNotFoundError:
                    continue
    finally:
        os.close(directory)
    return count


def main():
    if sys.argv[1:] == [FRAMES.name]:
        try:
            count = clear_frames(USER_HOME, FRAMES.relative_to(USER_HOME))
        except FileNotFoundError:
            count = 0
        print(f"Removed {count} generated PNG frames.")
        return

    if sys.argv[1:] == ["hook"] and STATE.is_file():
        event = json.load(sys.stdin)
        if event.get("hook_event_name") != "PreToolUse" or event.get("tool_name") != "Bash":
            return
        tool_input = event["tool_input"]
        if event.get("permission_mode") == "plan" or tool_input.get("dangerouslyDisableSandbox"):
            return
        result = decision(tool_input["command"], event["cwd"], enabled=True)
        if result:
            if "updatedInput" in result:
                result["updatedInput"] = tool_input | result["updatedInput"]
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **result}}))


if __name__ == "__main__":
    main()
