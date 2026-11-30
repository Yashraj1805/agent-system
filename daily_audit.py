"""Runs automatically at 6:00 PM every day (via a Windows Scheduled Task) to
audit today's timesheet and build a local Excel draft for the user to check
and edit before daily_upload.py logs it to the real timesheet at 6:20 PM.
Shift hours are 10:00 AM-6:30 PM, so this runs 30 min before shift end.

Talks to the already-running `adk web` server via agent_client (shared with
the other scheduled scripts), same pattern as auto_clock_in.py.

The numbers used in the sheet come from get_shift_summary()'s own returned
text via the tool's raw functionResponse - not the LLM's paraphrased reply -
so the hours in the sheet are exact, not an LLM's arithmetic guess.
"""

import csv
from datetime import datetime
from pathlib import Path
import re
import time

from dotenv import load_dotenv
from openpyxl import Workbook

import agent_client

try:
  from winotify import Notification
except ImportError:
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

REVIEW_DIR = Path.home() / "Desktop" / "Timesheet Review"
ACTIVITY_LOG_DIR = PROJECT_ROOT / "activity_logs"
LOG_PATH = PROJECT_ROOT / "logs" / "daily_audit.log"
STARTUP_WAIT_SECONDS = 120
PLACEHOLDER_TEXT = "<describe what you worked on for this time>"
MERGE_GAP_MINUTES = 5  # merge same-app segments separated by a short gap


def _log(message: str) -> None:
  LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
  timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
  line = f"[{timestamp}] {message}"
  try:
    print(line)
  except UnicodeEncodeError:
    print(line.encode("ascii", errors="replace").decode("ascii"))
  with LOG_PATH.open("a", encoding="utf-8") as f:
    f.write(line + "\n")


def _notify(title: str, message: str) -> None:
  if Notification is None:
    return
  try:
    Notification(
        app_id="Agent System - Daily Audit",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001
    _log(f"Failed to show toast notification: {exc}")


def _call_tool_and_get_raw_result(session_id: str, message: str, tool_name: str) -> str | None:
  """Sends a message and returns the named tool's raw functionResponse text,
  not the LLM's paraphrased final reply - so downstream parsing is exact."""
  ok, events, error = agent_client.run_message(session_id, message, log=_log, timeout=120)
  if not ok:
    _log(f"Tool call for {tool_name!r} failed: {error}")
    return None
  return agent_client.extract_tool_result(events, tool_name)


def _parse_summary(summary: str) -> dict:
  parsed = {"logged_hours": None, "target_hours": None, "gap_hours": None}
  logged_match = re.search(r"Logged so far today:\s*([\d.]+)\s*/\s*([\d.]+)\s*hrs", summary)
  if logged_match:
    parsed["logged_hours"] = float(logged_match.group(1))
    parsed["target_hours"] = float(logged_match.group(2))
  gap_match = re.search(r"Unaccounted gap.*?:\s*([\d.]+)\s*hrs", summary)
  if gap_match:
    parsed["gap_hours"] = float(gap_match.group(1))
  return parsed


def _read_activity_segments(date_str: str) -> list[dict]:
  path = ACTIVITY_LOG_DIR / f"{date_str}.csv"
  if not path.exists():
    return []
  with path.open(encoding="utf-8") as f:
    return list(csv.DictReader(f))


def _consolidate_segments(segments: list[dict]) -> list[dict]:
  """Merges consecutive same-app segments separated by a short gap, so a
  handful of quick alt-tabs don't blow up into dozens of near-duplicate
  rows in the timeline."""
  consolidated = []
  current = None

  for seg in segments:
    process = seg["process"]
    start_dt = datetime.strptime(seg["start"], "%H:%M:%S")
    end_dt = datetime.strptime(seg["end"], "%H:%M:%S")
    duration_min = float(seg["duration_min"])
    title = seg["window_title"]

    if (
        current
        and current["process"] == process
        and (start_dt - current["end_dt"]).total_seconds() / 60 <= MERGE_GAP_MINUTES
    ):
      current["end"] = seg["end"]
      current["end_dt"] = end_dt
      current["duration_min"] += duration_min
      if title not in current["titles"]:
        current["titles"].append(title)
    else:
      if current:
        consolidated.append(current)
      current = {
          "process": process,
          "start": seg["start"],
          "end": seg["end"],
          "end_dt": end_dt,
          "duration_min": duration_min,
          "titles": [title],
      }

  if current:
    consolidated.append(current)
  return consolidated


def _build_sheet(path: Path, parsed: dict, raw_summary: str, activity_segments: list[dict]) -> None:
  wb = Workbook()
  ws = wb.active
  ws.title = "Today"
  ws.append(["Description", "Hours", "Action"])

  if parsed["logged_hours"] is not None:
    ws.append([
        "Already logged on the timesheet (per system)",
        parsed["logged_hours"],
        "Do NOT re-log - already recorded on the site",
    ])

  gap = parsed["gap_hours"] or 0
  if gap > 0.15:
    ws.append([
        PLACEHOLDER_TEXT,
        gap,
        "Fill in - see the 'Activity Timeline' tab for what you were"
        " actually doing, then describe it here. Will be logged at 6:20 PM.",
    ])
  else:
    ws.append(["(no gap - fully accounted for)", 0, "Nothing to add"])

  # A couple of spare rows in case the gap should be split across tasks.
  ws.append(["", 0, "Optional - add another task here if needed"])
  ws.append(["", 0, "Optional - add another task here if needed"])

  ws.append([])
  ws.append(["Raw audit info (for reference, not uploaded):"])
  for line in raw_summary.splitlines():
    if not line.startswith("Raw page text:"):
      ws.append([line])

  for col, width in zip("ABC", (45, 10, 60)):
    ws.column_dimensions[col].width = width

  if activity_segments:
    timeline = wb.create_sheet("Activity Timeline")
    timeline.append(["Start", "End", "Duration (hrs)", "Application", "Sample Window Titles"])
    for seg in activity_segments:
      timeline.append([
          seg["start"],
          seg["end"],
          round(seg["duration_min"] / 60, 2),
          seg["process"],
          " | ".join(seg["titles"][:3]),
      ])
    for col, width in zip("ABCDE", (10, 10, 14, 22, 80)):
      timeline.column_dimensions[col].width = width

  path.parent.mkdir(parents=True, exist_ok=True)
  wb.save(path)


def main() -> None:
  if not agent_client.wait_for_server(STARTUP_WAIT_SECONDS):
    _log("Gave up waiting for adk web server to come up - no audit sheet built.")
    return

  today = time.strftime("%Y-%m-%d")
  session_id = f"daily-audit-{time.strftime('%Y%m%d-%H%M%S')}"

  agent_client.new_session_with_id(session_id)

  raw_summary = _call_tool_and_get_raw_result(
      session_id,
      "Call get_shift_summary and return its result as-is.",
      "get_shift_summary",
  )

  if not raw_summary:
    _log("Could not get a shift summary from web_task_agent - no audit sheet built.")
    _notify("Daily audit failed", "Could not read today's timesheet status - check logs/daily_audit.log")
    return

  parsed = _parse_summary(raw_summary)
  _log(f"Shift summary: {raw_summary}")

  raw_segments = _read_activity_segments(today)
  activity_segments = _consolidate_segments(raw_segments)
  _log(f"Activity timeline: {len(raw_segments)} raw segments -> {len(activity_segments)} consolidated")

  sheet_path = REVIEW_DIR / f"{today}.xlsx"
  _build_sheet(sheet_path, parsed, raw_summary, activity_segments)
  _log(f"Built audit sheet at {sheet_path}")

  gap = parsed["gap_hours"] or 0
  timeline_note = " (see the Activity Timeline tab)" if activity_segments else ""
  if gap > 0.15:
    body = f"{gap} hrs unaccounted today{timeline_note}. Check and fill in {sheet_path.name} by 6:20 PM."
  else:
    body = f"Today's hours are fully accounted for. Review {sheet_path.name} before 6:20 PM anyway."
  _notify("Daily task review ready - check kar lo", body)


if __name__ == "__main__":
  main()
