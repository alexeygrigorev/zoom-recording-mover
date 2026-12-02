#!/usr/bin/env python3
"""Copy completed local Zoom podcast recordings to S3."""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from uuid import UUID


APP_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ZoomPodcastUpload"
ZOOM_DIR = Path.home() / "Documents" / "Zoom"
UPLOADED = ".zoom-s3-uploaded"
PODCAST = re.compile(r"\bdatatalks\s*\.?\s*club\s+podcast\b", re.IGNORECASE)
MEDIA_SUFFIXES = {".m4a", ".mp4"}
INCOMPLETE_SUFFIXES = {".tmp", ".zoom", ".partial"}
SETTLE_SECONDS = 120


def recording_files(folder):
    """Return the current file snapshot, or None while Zoom is converting."""
    files = {}
    for path in folder.rglob("*"):
        if path.is_symlink() or path.suffix.lower() in INCOMPLETE_SUFFIXES:
            return None
        if path.is_file():
            stat = path.stat()
            files[path.relative_to(folder)] = (stat.st_size, stat.st_mtime_ns)

    if not any(
        path.suffix.lower() in MEDIA_SUFFIXES and len(path.parts) == 1 and size > 0
        for path, (size, _) in files.items()
    ):
        return None

    newest = max(mtime_ns for _, mtime_ns in files.values())
    if time.time_ns() - newest < SETTLE_SECONDS * 1_000_000_000:
        return None
    return files


def upload(aws, folder, destination, profile, dry_run):
    before = recording_files(folder)
    if before is None:
        print(f"Waiting for completed Zoom files in {folder.name}", flush=True)
        return False

    target = f"{destination}/{folder.name}/"
    command = [aws]
    if profile:
        command += ["--profile", profile]
    command += [
        "s3", "sync", str(folder), target, "--no-follow-symlinks",
        "--exclude", UPLOADED, "--exclude", "processed", "--no-progress",
    ]
    if dry_run:
        command.append("--dryrun")
    print(f"{'Checking' if dry_run else 'Uploading'} {folder.name}", flush=True)
    subprocess.run(command, check=True)
    if not dry_run:
        if recording_files(folder) != before:
            raise RuntimeError(f"Zoom files changed during upload: {folder.name}")
        (folder / UPLOADED).write_text(f"{target}\n", encoding="utf-8")
    return True


def settings(path):
    with path.open(encoding="utf-8-sig") as stream:
        config = json.load(stream)
    destination = config["destination"].rstrip("/")
    if not destination.startswith("s3://") or not destination[5:]:
        raise ValueError("destination must be an S3 URI")
    return (
        destination,
        config.get("profile"),
        date.fromisoformat(config["recordings_from"]),
        Path(config.get("zoom_dir", ZOOM_DIR)).expanduser(),
    )


def confirm_podcast(card_id):
    """Check current eligibility for an operator-verified folder association."""
    dataops = shutil.which("dataops")
    if not dataops:
        raise SystemExit("DataOps CLI was not found on PATH")
    try:
        result = subprocess.run(
            [dataops, "event", "show", card_id, "--json"],
            check=True, capture_output=True, encoding="utf-8", timeout=30,
        )
        record = json.loads(result.stdout)
        card, episode, event = (record[key] for key in ("card", "episode", "event"))
        eligible = (
            card["id"] == episode["cardId"] == event["cardId"] == card_id
            and card["status"] == "active"
            and bool(event["id"])
            and episode["recordingHoldId"] == event["id"]
            and episode["status"] in {"recorded", "edited", "scheduled", "published"}
            and episode["recordingEventStatus"] == "approved"
            and event["status"] == "confirmed"
            and event["lifecycleStatus"] == "confirmed"
        )
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise SystemExit("Could not verify the podcast in DataOps") from None
    if not eligible:
        raise SystemExit("DataOps does not confirm an eligible recorded podcast for this Card")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=APP_DIR / "config.json")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--all", action="store_true", help="Process all pending folders")
    parser.add_argument(
        "--confirmed-recording", nargs=2, metavar=("CARD_ID", "EXACT_FOLDER"),
        help="Process only the exact Zoom folder independently verified for this DataOps Card",
    )
    args = parser.parse_args()

    card_id = folder_name = None
    if args.confirmed_recording:
        if args.all:
            parser.error("--confirmed-recording cannot be combined with --all")
        card_id, folder_name = args.confirmed_recording
        try:
            card_id = str(UUID(card_id))
        except ValueError:
            parser.error("--confirmed-recording requires a DataOps Card UUID")

    destination, profile, recordings_from, zoom_dir = settings(args.config)
    aws = shutil.which("aws")
    if not aws:
        raise RuntimeError("AWS CLI was not found on PATH")

    folders = sorted(
        (folder for folder in zoom_dir.iterdir() if folder.is_dir()),
        key=lambda folder: folder.name,
        reverse=True,
    )
    for folder in folders:
        if folder.is_symlink():
            continue
        if folder_name is not None:
            if folder.name != folder_name:
                continue
        elif not PODCAST.search(folder.name):
            continue
        try:
            recorded_on = date.fromisoformat(folder.name[:10])
        except ValueError:
            continue
        if recorded_on < recordings_from:
            continue
        if (folder / UPLOADED).exists() or (folder / "processed").exists():
            continue
        if card_id is not None:
            confirm_podcast(card_id)
        if upload(aws, folder, destination, profile, args.dry_run) and not args.all:
            return
        if card_id is not None:
            raise SystemExit("The confirmed Zoom folder is still waiting for completed files")
    if card_id is not None:
        raise SystemExit("No pending Zoom folder matched the exact name and configured cutoff")


if __name__ == "__main__":
    main()
