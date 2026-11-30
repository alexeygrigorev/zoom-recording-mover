# Upload Zoom podcast recordings to S3

The hourly Windows task `zoom-move-recording` runs `run.vbs`. It copies one
completed DataTalks.Club podcast recording per run. Each recording keeps its
original Zoom folder name and directory structure under the configured S3
prefix. The recording stays on the computer.

## Setup

Install Python 3 and AWS CLI v2 on Windows. Configure the task's Windows
account with AWS credentials that can list and upload to the designated prefix.

Create `%LOCALAPPDATA%\ZoomPodcastUpload\config.json`:

```json
{
  "destination": "s3://example-private-recordings-bucket/recordings",
  "recordings_from": "2026-01-01",
  "profile": "podcast-recording-uploader"
}
```

Set `recordings_from` to the first date to include during cutover. The optional
`profile` selects a named AWS profile. The optional `zoom_dir` overrides the
default `%USERPROFILE%\Documents\Zoom`.

Use `python run.py --dry-run` to preview the next upload. Add `--all` to include
all eligible folders in one run. Zoom folders with unconverted or recently
modified files are deferred. Existing recordings marked `processed` by the
previous uploader are skipped. A successful upload writes the local marker
`.zoom-s3-uploaded` so the scheduled job can skip that folder on subsequent runs.

The task returns the uploader's exit code. Its log is
`%LOCALAPPDATA%\ZoomPodcastUpload\upload.log`. The bucket lifecycle moves eligible
objects to S3 Standard-IA after 30 days and expires objects after 60 days.
