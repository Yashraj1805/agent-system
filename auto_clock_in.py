"""Runs automatically at login and repeatedly from 10:00 AM-6:00 PM (via a
Windows Scheduled Task, every 15 min, with StartWhenAvailable so a missed
tick - e.g. laptop locked/asleep right at shift start - is picked up the
moment the laptop is next interactively unlocked that day) to clock in on
the timesheet site without any manual chat message. Enforces that window
itself (not just via the scheduled task) so a login/unlock outside 10
AM-6 PM is a no-op. Shift hours are 10:00 AM-6:30 PM; the window here
intentionally stops at 6 PM, before the evening clock-out flow takes over.

The window used to be a tight 90-minute slot right at shift start with no
catch-up: if the laptop wasn't logged on and actively in use during that
slot (sleeping in, a late start, a morning meeting away from the desk),
clock-in was simply missed for the whole day - clockin_confirmed_date.txt
going stale for multiple days running was the symptom. Widening the window
through 6 PM plus StartWhenAvailable on the scheduled task (see README)
fixes that: any unlock before 6 PM still gets a shot at clocking in.

To avoid burning a Claude API call on every tick, this only actually talks
to the agent when BOTH are true:
  1. The laptop was actually just interacted with (checked locally via
     win32api.GetLastInputInfo - no LLM call needed) - i.e. it's genuinely
     awake and in use right now, not sitting idle/asleep while the
     scheduled task fires on schedule regardless.
  2. Clock-in hasn't already been confirmed for today (tracked in a small
     local state file) - once confirmed, every later tick that day is
     skipped entirely, so a normal day costs one Claude call, not dozens.

Talks to the already-running `adk web` server over HTTP (via agent_client,
shared with the other scheduled scripts - see its module docstring for why)
rather than spinning up its own Playwright instance, so it shares the same
persistent browser context/profile that the web_task_agent tool functions
already manage inside that server process - avoiding a second process
fighting over the same browser profile lock.
"""

from datetime import datetime, time as dtime
from pathlib import Path
import time

from dotenv import load_dotenv

import agent_client

try:
  import win32api
except ImportError:
  win32api = None

try:
  from winotify import Notification
except ImportError:
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

LOG_PATH = PROJECT_ROOT / "logs" / "auto_clock_in.log"
CONFIRMED_STATE_PATH = PROJECT_ROOT / "logs" / "clockin_confirmed_date.txt"
STARTUP_WAIT_SECONDS = 120
# Hard window, enforced here regardless of what actually triggered this run
# (the Startup-folder shortcut has no time-of-day awareness on its own - it
# fires on any fresh logon, including ones well outside the morning check
# window, e.g. an afternoon restart) - only the scheduled-task trigger AND
# this in-code check together guarantee it never runs outside the window.
WINDOW_START = dtime(10, 0)
WINDOW_END = dtime(18, 0)
IDLE_THRESHOLD_SECONDS = 120  # only proceed if used within the last 2 min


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
        app_id="Agent System - Auto Clock In",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001
    _log(f"Failed to show toast notification: {exc}")


def _idle_seconds() -> float | None:
  """Seconds since the last keyboard/mouse input - a free, local proxy for
  "is this laptop actually awake and in use right now", no LLM call needed."""
  if win32api is None:
    return None
  return (win32api.GetTickCount() - win32api.GetLastInputInfo()) / 1000.0


def _already_confirmed_today() -> bool:
  if not CONFIRMED_STATE_PATH.exists():
    return False
  return CONFIRMED_STATE_PATH.read_text(encoding="utf-8").strip() == time.strftime("%Y-%m-%d")


def _mark_confirmed_today() -> None:
  CONFIRMED_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
  CONFIRMED_STATE_PATH.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")


def main() -> None:
  now_time = datetime.now().time()
  if not (WINDOW_START <= now_time <= WINDOW_END):
    _log(
        f"Current time {now_time.strftime('%H:%M')} is outside the"
        f" {WINDOW_START.strftime('%H:%M')}-{WINDOW_END.strftime('%H:%M')}"
        " morning check window - skipping (this run was likely triggered by"
        " a login/unlock at an unusual time, not the normal morning start)."
    )
    return

  if _already_confirmed_today():
    _log("Already confirmed clocked-in for today - skipping (no Claude call).")
    return

  idle = _idle_seconds()
  if idle is not None and idle > IDLE_THRESHOLD_SECONDS:
    _log(
        f"Laptop idle for {idle:.0f}s (>{IDLE_THRESHOLD_SECONDS}s) - likely"
        " asleep or unattended, skipping this tick (no Claude call)."
    )
    return

  if not agent_client.wait_for_server(STARTUP_WAIT_SECONDS):
    _log("Gave up waiting for adk web server to come up - not clocking in.")
    return

  # A fresh session every run, not one shared per day - reusing a session
  # id across runs means a single interrupted run (e.g. server restarted
  # mid-request) leaves it permanently corrupted for every later run that
  # day (dangling tool_use with no tool_result -> every future call 500s).
  session_id = f"auto-clockin-{time.strftime('%Y%m%d-%H%M%S')}"
  agent_client.new_session_with_id(session_id)

  ok, events, error = agent_client.run_message(
      session_id,
      "This is the shift-start boot check. Open the timesheet site and"
      " check your status. If it shows you're already Clocked In,"
      " cross-verify that's genuine (not a stale display) by logging out"
      " and logging back in, then checking status again fresh - only trust"
      " that post-relogin read. If the verified status shows you're NOT"
      " actually clocked in, clock in now. If it's genuinely already"
      " clocked in, do nothing further. Do not log any task.",
      log=_log,
      timeout=180,
  )

  if not ok:
    _log(f"Auto clock-in request failed: {error}")
    _notify("Auto clock-in failed", f"{error[:200]} - check logs/auto_clock_in.log")
    return

  final_text = agent_client.extract_final_text(events)

  _log(f"Auto clock-in result: {final_text}")
  _notify("Auto clock-in", final_text[:250] if final_text else "Done - see logs for details.")

  # Don't trust keyword-matching against the LLM's narrated final_text to
  # decide success - it can mention phrases like "session expired" while
  # describing a recovery it then completed successfully, which looked like
  # a failure to a naive substring check and left clockin_confirmed_date.txt
  # stale even after a real clock-in. Instead ask for get_shift_summary's
  # raw tool result (ground truth from the page, not an LLM paraphrase -
  # same pattern daily_audit.py uses) and check THAT for "Clocked in".
  ok2, events2, error2 = agent_client.run_message(
      session_id,
      "Call get_shift_summary and return its result as-is.",
      log=_log,
      timeout=60,
  )
  raw_status = agent_client.extract_tool_result(events2, "get_shift_summary") if ok2 else None

  if raw_status and "clocked in" in raw_status.lower():
    _mark_confirmed_today()
    _log("Verified via get_shift_summary - marked today as confirmed, later ticks today will be skipped.")
  else:
    _log(
        "Could not verify a genuine clocked-in state via get_shift_summary"
        f" ({error2 if not ok2 else raw_status!r}) - not marking confirmed,"
        " will retry on the next tick."
    )


if __name__ == "__main__":
  main()
