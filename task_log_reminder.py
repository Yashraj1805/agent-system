"""Runs automatically at 4:00 PM every day (via a Windows Scheduled Task) to
nudge you to log tasks progressively instead of letting a whole day's work
pile up unlogged until the 6:00 PM audit. Shift hours are 10:00 AM-6:30 PM.

Added after `logs/evening_clockout_check.log` history showed "GAP:" entries
where clock-out had to be blocked because hours weren't logged yet - this
catches that earlier in the day instead of only flagging it at shift end.

Purely a reminder - never logs or changes anything on the timesheet itself.
Only fires the notification if NOTHING has been logged yet today; if you've
already logged at least one task, it stays quiet.
"""

from datetime import datetime
from pathlib import Path
import re
import time

from dotenv import load_dotenv

import agent_client

try:
  from winotify import Notification
except ImportError:
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

LOG_PATH = PROJECT_ROOT / "logs" / "task_log_reminder.log"
STARTUP_WAIT_SECONDS = 60
# If StartWhenAvailable catches this up very late (laptop unlocked only after
# shift end), the 6:00 PM daily_audit.py already flags any gap - no point
# duplicating that reminder at, say, 7 PM.
LATEST_HOUR = 18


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
        app_id="Agent System - Task Log Reminder",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001
    _log(f"Failed to show toast notification: {exc}")


def main() -> None:
  if datetime.now().hour >= LATEST_HOUR:
    _log(
        f"Current time is at/after {LATEST_HOUR}:00 - skipping (the 6 PM"
        " daily audit already flags any unlogged gap by now)."
    )
    return

  if not agent_client.wait_for_server(STARTUP_WAIT_SECONDS):
    _log("Gave up waiting for adk web server to come up - no reminder check done.")
    return

  session_id = f"task-log-reminder-{time.strftime('%Y%m%d-%H%M%S')}"
  agent_client.new_session_with_id(session_id)

  ok, events, error = agent_client.run_message(
      session_id,
      "Call get_shift_summary and return its result as-is.",
      log=_log,
      timeout=60,
  )
  if not ok:
    _log(f"Could not get a shift summary - skipping reminder check: {error}")
    return

  raw_summary = agent_client.extract_tool_result(events, "get_shift_summary")
  if not raw_summary:
    _log("No shift summary tool result found - skipping reminder check.")
    return

  _log(f"Shift summary: {raw_summary}")

  logged_match = re.search(r"Logged so far today:\s*([\d.]+)\s*/\s*([\d.]+)\s*hrs", raw_summary)
  if not logged_match:
    _log("Could not parse logged hours from the summary - skipping reminder.")
    return

  logged_hours = float(logged_match.group(1))

  if logged_hours <= 0:
    _notify(
        "Log kar lo tasks - abhi tak kuch log nahi hua",
        "4 PM ho gaye hain aur aaj tak koi task log nahi hua. Thoda-thoda"
        " abhi log kar lo, warna 6 PM audit pe sab ek saath karna padega.",
    )
    _log("No tasks logged yet today - sent reminder notification.")
  else:
    _log(f"{logged_hours} hrs already logged today - no reminder needed.")


if __name__ == "__main__":
  main()
