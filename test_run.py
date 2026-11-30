import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import run


class UploadTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.folder = self.root / "2026-11-30 12.29.52 Guest at DataTalks.Club Podcast"
        self.folder.mkdir()
        self.write(self.folder / "video.mp4")
        (self.folder / "Audio Record").mkdir()
        self.write(self.folder / "Audio Record" / "guest.m4a")
        self.destination = "s3://private-test-bucket/recordings"

    def write(self, path):
        path.write_bytes(b"fixture")
        timestamp = time.time() - run.SETTLE_SECONDS - 60
        os.utime(path, (timestamp, timestamp))

    def test_recursive_upload_preserves_local_files_and_marks_success(self):
        with patch("run.subprocess.run") as command:
            self.assertTrue(run.upload("aws", self.folder, self.destination, "uploader", False))
        args = command.call_args.args[0]
        self.assertEqual(args[1:5], ["--profile", "uploader", "s3", "sync"])
        self.assertEqual(args[5:7], [str(self.folder), f"{self.destination}/{self.folder.name}/"])
        self.assertIn("--no-follow-symlinks", args)
        self.assertIn(run.UPLOADED, args)
        self.assertTrue((self.folder / "Audio Record" / "guest.m4a").exists())
        self.assertTrue((self.folder / run.UPLOADED).exists())

    def test_failed_upload_is_retryable(self):
        with patch("run.subprocess.run", side_effect=subprocess.CalledProcessError(1, "aws")):
            with self.assertRaises(subprocess.CalledProcessError):
                run.upload("aws", self.folder, self.destination, None, False)
        self.assertFalse((self.folder / run.UPLOADED).exists())

    def test_unconverted_and_new_files_are_deferred(self):
        pending = self.folder / "double_click_to_convert_01.zoom"
        self.write(pending)
        with patch("run.subprocess.run") as command:
            self.assertFalse(run.upload("aws", self.folder, self.destination, None, False))
            command.assert_not_called()
        pending.unlink()
        (self.folder / "video.mp4").touch()
        self.assertIsNone(run.recording_files(self.folder))

    def test_dry_run_does_not_mark_success(self):
        with patch("run.subprocess.run") as command:
            self.assertTrue(run.upload("aws", self.folder, self.destination, None, True))
            self.assertIn("--dryrun", command.call_args.args[0])
        self.assertFalse((self.folder / run.UPLOADED).exists())

    def test_scheduler_skips_old_recordings_and_legacy_markers(self):
        (self.folder / "processed").touch()
        (self.root / "2026-11-29 12.00.00 Guest at DataTalks.Club Podcast").mkdir()
        (self.root / "2026-11-30 14.00.00 Private Meeting").mkdir()
        next_recording = self.root / "2026-12-01 14.00.00 Guest at DataTalks.Club Podcast"
        next_recording.mkdir()
        config = self.root / "config.json"
        config.write_text(json.dumps({
            "destination": self.destination,
            "recordings_from": "2026-11-30",
            "zoom_dir": str(self.root),
        }), encoding="utf-8")
        with (
            patch.object(sys, "argv", ["run.py", "--config", str(config), "--all"]),
            patch("run.shutil.which", return_value="aws"),
            patch("run.upload", return_value=True) as upload,
        ):
            run.main()
        upload.assert_called_once_with("aws", next_recording, self.destination, None, False)


if __name__ == "__main__":
    unittest.main()
