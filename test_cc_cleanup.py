import os
import tempfile
import unittest
from pathlib import Path

import cc_cleanup as cleanup


class CleanupTests(unittest.TestCase):
    def test_exact_cleanup_is_approved(self):
        for command in (cleanup.COMMAND, f"rm -f -- {cleanup.FRAMES}/*.png"):
            with self.subTest(command=command):
                result = cleanup.decision(command, str(cleanup.PROJECT), enabled=True)
                self.assertEqual(result["permissionDecision"], "allow")
                self.assertEqual(result["updatedInput"]["command"], cleanup.COMMAND)

    def test_compound_command_gets_a_specific_retry_without_approval(self):
        cases = [
            f"cd /tmp && O={cleanup.FRAMES}; rm -f $O/*.png; python3 cap.py",
            f'cd /tmp && O="{cleanup.FRAMES}"; rm -f "${{O}}"/*.png; python3 cap.py',
            f"cd /tmp && O='{cleanup.FRAMES}'; rm -f -- ${{O}}/*.png; python3 cap.py",
        ]
        for command in cases:
            with self.subTest(command=command):
                result = cleanup.decision(command, str(cleanup.PROJECT), enabled=True)
                self.assertEqual(result["permissionDecision"], "deny")
                self.assertIn(cleanup.COMMAND, result["permissionDecisionReason"])

    def test_unrelated_disabled_or_composed_commands_are_never_approved(self):
        cases = [
            (cleanup.COMMAND, "/tmp", True),
            (cleanup.COMMAND, str(cleanup.PROJECT), False),
            (cleanup.COMMAND + "; touch /tmp/x", str(cleanup.PROJECT), True),
            ("rm -f $O/*.png", str(cleanup.PROJECT), True),
        ]
        for command, cwd, enabled in cases:
            with self.subTest(command=command, cwd=cwd, enabled=enabled):
                self.assertIsNone(cleanup.decision(command, cwd, enabled=enabled))

    def test_cleanup_only_removes_visible_regular_png_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            frames = root / "frames"
            frames.mkdir()
            (frames / "frame.png").touch()
            (frames / ".hidden.png").touch()
            (frames / "directory.png").mkdir()
            (frames / "other.txt").touch()
            (root / "outside.png").touch()
            (frames / "linked.png").symlink_to(root / "outside.png")
            self.assertEqual(cleanup.clear_frames(root, Path("frames")), 1)
            self.assertEqual(sorted(os.listdir(frames)),
                             [".hidden.png", "directory.png", "linked.png", "other.txt"])
            self.assertTrue((root / "outside.png").exists())

    def test_cleanup_refuses_symlinked_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "real").mkdir()
            (root / "real" / "frame.png").touch()
            (root / "alias").symlink_to(root / "real")
            with self.assertRaises(OSError):
                cleanup.clear_frames(root, Path("alias"))
            self.assertTrue((root / "real" / "frame.png").exists())
