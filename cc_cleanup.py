"""Remove the regular generated PNG frames from the known output directory."""

import os
import sys
from pathlib import Path

USER_HOME = Path.home()
FRAMES = USER_HOME / "think-in-lines-explains/research/54_explanation_acts/e1b_frames"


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



if __name__ == "__main__" and sys.argv[1:] == [FRAMES.name]:
    try:
        count = clear_frames(USER_HOME, FRAMES.relative_to(USER_HOME))
    except FileNotFoundError:
        count = 0
    print(f"Removed {count} generated PNG frames.")
