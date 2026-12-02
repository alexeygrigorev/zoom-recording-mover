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
        self.card_id = "11111111-2222-4333-8444-555555555555"
        self.confirmed_event = {
            "card": {"id": self.card_id, "status": "active"},
            "episode": {
                "cardId": self.card_id, "status": "recorded",
                "recordingEventStatus": "approved", "recordingHoldId": "hold",
            },
            "event": {
                "id": "hold", "cardId": self.card_id,
                "status": "confirmed", "lifecycleStatus": "confirmed",
            },
        }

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
        config = self.write_config()
        with (
            patch.object(sys, "argv", ["run.py", "--config", str(config), "--all"]),
            patch("run.shutil.which", return_value="aws") as which,
            patch("run.upload", return_value=True) as upload,
        ):
            run.main()
        which.assert_called_once_with("aws")
        upload.assert_called_once_with("aws", next_recording, self.destination, None, False)

    def write_config(self):
        config = self.root / "config.json"
        config.write_text(json.dumps({
            "destination": self.destination,
            "recordings_from": "2026-11-30",
            "zoom_dir": str(self.root),
        }), encoding="utf-8")
        return config

    def reused_room(self, prefix="2026-12-01 10.00.00"):
        folder = self.root / f"{prefix} Reused Training Room"
        folder.mkdir()
        self.write(folder / "video.mp4")
        (folder / "Audio Record").mkdir()
        self.write(folder / "Audio Record" / "guest.m4a")
        return folder

    def run_uploader(self, command, *args):
        def fake_cli(argv, **kwargs):
            if argv[0] == "dataops":
                return subprocess.CompletedProcess(
                    argv, 0, stdout=json.dumps(self.confirmed_event),
                )
            return subprocess.CompletedProcess(argv, 0)

        command.side_effect = fake_cli
        with (
            patch.object(sys, "argv", ["run.py", "--config", str(self.write_config()), *args]),
            patch("run.shutil.which", side_effect=lambda name: name),
        ):
            run.main()

    def test_exact_handoff_uploads_only_verified_full_folder(self):
        verified = self.reused_room()
        unrelated = self.reused_room("2026-12-01 10.00.01")
        with patch("run.subprocess.run") as command:
            self.run_uploader(command, "--confirmed-recording", self.card_id, verified.name)
        lookup, sync = [call.args[0] for call in command.call_args_list]
        self.assertEqual(lookup, ["dataops", "event", "show", self.card_id, "--json"])
        target = f"{self.destination}/{verified.name}/"
        self.assertEqual(sync[1:5], ["s3", "sync", str(verified), target])
        self.assertTrue((verified / "Audio Record" / "guest.m4a").exists())
        self.assertEqual((verified / run.UPLOADED).read_text().strip(), target)
        self.assertFalse((unrelated / run.UPLOADED).exists())
        self.assertFalse((self.folder / run.UPLOADED).exists())

    def test_same_room_and_time_without_exact_handoff_stay_untouched(self):
        self.reused_room()
        self.reused_room("2026-12-01 10.00.01")
        with patch("run.subprocess.run") as command:
            with self.assertRaisesRegex(SystemExit, "No pending Zoom folder"):
                self.run_uploader(
                    command, "--confirmed-recording", self.card_id,
                    "2026-12-01 10.00.00 Reused",
                )
            command.assert_not_called()
            self.run_uploader(command, "--all")
        self.assertEqual(command.call_count, 1)
        self.assertEqual(command.call_args.args[0][3], str(self.folder))

    def test_handoff_rejects_withdrawn_or_mismatched_dataops_records(self):
        folder = self.reused_room()
        for section, key, value in (
            ("episode", "status", "cancelled"),
            ("event", "lifecycleStatus", "released"),
            ("episode", "recordingHoldId", "unrelated-hold"),
            ("episode", "cardId", "unrelated-card"),
        ):
            with self.subTest(section=section, key=key), patch.dict(
                self.confirmed_event[section], {key: value},
            ), patch("run.subprocess.run") as command:
                with self.assertRaisesRegex(SystemExit, "does not confirm"):
                    self.run_uploader(command, "--confirmed-recording", self.card_id, folder.name)
                self.assertEqual(command.call_count, 1)
                self.assertFalse((folder / run.UPLOADED).exists())

    def test_handoff_fails_closed_when_dataops_cannot_supply_a_record(self):
        folder = self.reused_room()
        self.confirmed_event = {}
        with patch("run.subprocess.run") as command:
            with self.assertRaisesRegex(SystemExit, "Could not verify"):
                self.run_uploader(command, "--confirmed-recording", self.card_id, folder.name)
        self.assertEqual(command.call_count, 1)
        self.assertFalse((folder / run.UPLOADED).exists())

    def test_handoff_respects_cutoff_and_both_processed_markers(self):
        old = self.reused_room("2026-11-29 10.00.00")
        for folder, marker in (
            (old, None),
            (self.reused_room(), "processed"),
            (self.reused_room("2026-12-01 11.00.00"), run.UPLOADED),
        ):
            with self.subTest(folder=folder.name), patch("run.subprocess.run") as command:
                if marker:
                    self.write(folder / marker)
                with self.assertRaisesRegex(SystemExit, "No pending Zoom folder"):
                    self.run_uploader(command, "--confirmed-recording", self.card_id, folder.name)
                command.assert_not_called()

    def test_handoff_defers_unconverted_recording(self):
        folder = self.reused_room()
        self.write(folder / "double_click_to_convert_01.zoom")
        with patch("run.subprocess.run") as command:
            with self.assertRaisesRegex(SystemExit, "waiting for completed files"):
                self.run_uploader(command, "--confirmed-recording", self.card_id, folder.name)
        self.assertEqual(command.call_count, 1)
        self.assertFalse((folder / run.UPLOADED).exists())


if __name__ == "__main__":
    unittest.main()
