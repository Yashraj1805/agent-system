"""Passively tracks which application/window is in the foreground throughout
the day, so daily_audit.py can show you a real timestamped timeline of what
you actually worked on - instead of you having to reconstruct your day from
memory at 6:00 PM.

Runs continuously in the background (started by start_all.ps1, alongside
adk web / the supervisor / auto_clock_in). Polls the foreground window every
POLL_SECONDS and only writes a new row when the window/app actually changes
- so the log stays a small, readable list of "block of time on one thing"
segments, not a firehose of duplicate polls.

Privacy note: this only writes to a local CSV file under activity_logs/ -
nothing leaves this laptop, but window titles can contain things like email
subjects or document names, so treat that folder like any other personal log.
"""

import csv
from pathlib import Path
import time

import psutil
import win32gui
import win32process

PROJECT_ROOT = Path(__file__).resolve().parent
LOG_DIR = PROJECT_ROOT / "activity_logs"
POLL_SECONDS = 30
MIN_SEGMENT_MINUTES = 0.5  # drop accidental alt-tab blips shorter than this


def _get_active_window() -> tuple[str, str]:
  hwnd = win32gui.GetForegroundWindow()
  title = win32gui.GetWindowText(hwnd) or "(no title)"
  try:
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    process_name = psutil.Process(pid).name()
  except Exception:  # noqa: BLE001 - process may have exited between calls
    process_name = "(unknown)"
  return title, process_name


def _today_log_path() -> Path:
  return LOG_DIR / f"{time.strftime('%Y-%m-%d')}.csv"


def _write_segment(start_ts: float, end_ts: float, title: str, process_name: str) -> None:
  duration_min = round((end_ts - start_ts) / 60, 1)
  if duration_min < MIN_SEGMENT_MINUTES:
    return

  path = _today_log_path()
  is_new = not path.exists()
  LOG_DIR.mkdir(parents=True, exist_ok=True)
  with path.open("a", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    if is_new:
      writer.writerow(["start", "end", "duration_min", "window_title", "process"])
    writer.writerow([
        time.strftime("%H:%M:%S", time.localtime(start_ts)),
        time.strftime("%H:%M:%S", time.localtime(end_ts)),
        duration_min,
        title,
        process_name,
    ])


def main() -> None:
  LOG_DIR.mkdir(parents=True, exist_ok=True)
  current_title, current_process, segment_start = None, None, None

  while True:
    try:
      title, process_name = _get_active_window()
    except Exception:  # noqa: BLE001 - never let a transient win32 error kill the loop
      time.sleep(POLL_SECONDS)
      continue

    if title != current_title or process_name != current_process:
      if current_title is not None:
        _write_segment(segment_start, time.time(), current_title, current_process)
      current_title, current_process, segment_start = title, process_name, time.time()

    time.sleep(POLL_SECONDS)


if __name__ == "__main__":
  main()
