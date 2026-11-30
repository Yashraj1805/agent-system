"""Runs automatically at 6:30 PM every day (via a Windows Scheduled Task) to
check whether today's shift has been clocked out, and clocks out
automatically if it hasn't. Shift hours are 10:00 AM-6:30 PM.

Before clocking out, it checks that today's hours are actually fully
logged (via get_shift_summary) - it will NOT clock out with a meaningful
unaccounted gap still open, since that would lock in the day with unlogged
work. In that case it just notifies you instead of clocking out.

Talks to the already-running `adk web` server over HTTP via agent_client
(shared with the other scheduled scripts) so it shares web_task_agent's one
persistent browser context.
"""

from datetime import datetime
from pathlib import Path
import time

from dotenv import load_dotenv

import agent_client

try:
  from winotify import Notification
except ImportError:
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

LOG_PATH = PROJECT_ROOT / "logs" / "evening_clockout_check.log"
STARTUP_WAIT_SECONDS = 120
EARLIEST_HOUR = 18  # don't attempt a clock-out check before 6 PM local time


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
        app_id="Agent System - Evening Clock Out",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001
    _log(f"Failed to show toast notification: {exc}")


def main() -> None:
  if datetime.now().hour < EARLIEST_HOUR:
    _log(
        f"Current time is before {EARLIEST_HOUR}:00 - skipping the"
        " clock-out check (ran earlier than expected)."
    )
    return

  if not agent_client.wait_for_server(STARTUP_WAIT_SECONDS):
    _log("Gave up waiting for adk web server to come up - not checking clock-out.")
    return

  session_id = f"evening-clockout-{time.strftime('%Y%m%d-%H%M%S')}"
  agent_client.new_session_with_id(session_id)

  ok, events, error = agent_client.run_message(
      session_id,
      "This is the evening clock-out check (shift ends 6:30 PM). First call"
      " get_shift_summary. If it shows a meaningful unaccounted gap between"
      " elapsed and logged hours (more than a few minutes), DO NOT clock"
      " out - today's tasks aren't fully logged yet. Instead reply starting"
      " with 'GAP:' followed by the gap amount, so this can be flagged"
      " rather than clocking out with unlogged time. If hours are fully"
      " reconciled (no meaningful gap), then check whether you're still"
      " clocked in - if so, clock out now; if already clocked out, do"
      " nothing. Do not log any task yourself either way.",
      log=_log,
      timeout=180,
  )

  if not ok:
    _log(f"Evening clock-out check failed: {error}")
    _notify("Evening clock-out check failed", f"{error[:200]} - check logs/evening_clockout_check.log")
    return

  final_text = agent_client.extract_final_text(events)

  _log(f"Evening clock-out check result: {final_text}")

  if "gap:" in final_text.lower() or "unaccounted" in final_text.lower():
    _notify(
        "NOT clocked out - tasks incomplete",
        "You still have unlogged hours today - fill in the review sheet"
        f" or log tasks before clocking out. {final_text[:200]}",
    )
  else:
    _notify(
        "Evening clock-out check",
        final_text[:250] if final_text else "Done - see logs for details.",
    )


if __name__ == "__main__":
  main()
