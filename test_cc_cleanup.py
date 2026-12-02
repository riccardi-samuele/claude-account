import os
import tempfile
import unittest
from pathlib import Path

import cc_cleanup as cleanup


class CleanupTests(unittest.TestCase):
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
