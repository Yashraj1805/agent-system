"""Runs automatically at 6:20 PM every day (via a Windows Scheduled Task),
20 minutes after daily_audit.py and 10 minutes before the 6:30 PM shift end
/ clock-out check. Reads today's (possibly user-edited) Excel sheet from
timesheet_review/ and logs every real task row to the actual timesheet site
via web_task_agent.

Skips rows that are informational only (the "already logged" row) or still
contain the unedited placeholder text - those are treated as "user didn't
fill this in" rather than guessed at.
"""

from pathlib import Path
import time

from dotenv import load_dotenv
from openpyxl import load_workbook

import agent_client

try:
  from winotify import Notification
except ImportError:
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

REVIEW_DIR = Path.home() / "Desktop" / "Timesheet Review"
LOG_PATH = PROJECT_ROOT / "logs" / "daily_upload.log"
STARTUP_WAIT_SECONDS = 60
PLACEHOLDER_TEXT = "<describe what you worked on for this time>"
SKIP_MARKERS = ("already logged", "already recorded", "nothing to add", "optional")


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
        app_id="Agent System - Daily Upload",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001
    _log(f"Failed to show toast notification: {exc}")


def _load_ai_suggestion(today: str) -> str | None:
  """Returns the exact text daily_audit.py suggested for today's gap row
  (if it suggested one), so a row can be flagged as the AI's unedited guess
  vs. something you actually wrote or changed."""
  path = PROJECT_ROOT / "logs" / f"ai_suggestion_{today}.txt"
  if not path.exists():
    return None
  return path.read_text(encoding="utf-8").strip() or None


def _read_task_rows(path: Path) -> list[tuple[str, float]]:
  wb = load_workbook(path)
  ws = wb["Today"] if "Today" in wb.sheetnames else wb.active

  rows = []
  for row in ws.iter_rows(min_row=2, values_only=True):
    description, hours, action = (row + (None, None, None))[:3]
    if not description or not hours:
      continue
    description = str(description).strip()
    action_text = (str(action) if action else "").lower()

    if description == PLACEHOLDER_TEXT:
      continue
    if any(marker in action_text for marker in SKIP_MARKERS):
      continue
    try:
      hours = float(hours)
    except (TypeError, ValueError):
      continue
    if hours <= 0:
      continue

    rows.append((description, hours))
  return rows


def _log_task(description: str, hours: float) -> str:
  session_id = agent_client.new_session_auto_id()
  ok, events, error = agent_client.run_message(
      session_id,
      f"Log today's task: {description} ({hours}h)",
      log=_log,
      timeout=120,
  )
  if not ok:
    raise RuntimeError(f"Logging task {description!r} failed: {error}")
  return agent_client.extract_final_text(events)


def _submit_timesheet() -> str:
  session_id = agent_client.new_session_auto_id()
  ok, events, error = agent_client.run_message(
      session_id,
      "All of today's tasks are logged now. Call submit_timesheet and tell"
      " me exactly what it returned.",
      log=_log,
      timeout=120,
  )
  if not ok:
    raise RuntimeError(f"Submitting timesheet failed: {error}")
  return agent_client.extract_final_text(events)


def main() -> None:
  today = time.strftime("%Y-%m-%d")
  sheet_path = REVIEW_DIR / f"{today}.xlsx"

  if not sheet_path.exists():
    _log(f"No audit sheet found at {sheet_path} - nothing to upload.")
    return

  if not agent_client.wait_for_server(STARTUP_WAIT_SECONDS):
    _log("Gave up waiting for adk web server to come up - could not upload.")
    _notify("Daily upload failed", "adk web server wasn't reachable - check logs/daily_upload.log")
    return

  rows = _read_task_rows(sheet_path)
  if not rows:
    _log("No fillable task rows found in the sheet - nothing to upload.")
    _notify("Daily upload skipped", "No new tasks were filled in today's review sheet.")
    return

  ai_suggestion = _load_ai_suggestion(today)

  results = []
  unreviewed_count = 0
  for description, hours in rows:
    # Audit trail: was this row actually looked at, or is it the AI's raw
    # guess going to the real timesheet completely unreviewed? Both used to
    # log identically, which made "did anyone actually check this" invisible.
    is_unreviewed_ai_guess = bool(ai_suggestion) and description.strip() == ai_suggestion.strip()
    tag = "AI-UNREVIEWED" if is_unreviewed_ai_guess else "user-provided"
    if is_unreviewed_ai_guess:
      unreviewed_count += 1

    _log(f"Logging [{tag}]: {description} ({hours}h)")
    result = _log_task(description, hours)
    _log(f"Result: {result}")
    results.append(f"{description} ({hours}h)")

  _notify(
      "Daily tasks logged",
      f"Logged {len(results)} task(s): " + "; ".join(results[:3]),
  )
  if unreviewed_count:
    _log(
        f"{unreviewed_count} of {len(rows)} logged task(s) went in as the"
        " AI's raw suggestion, unedited - no one actually reviewed the"
        " description before it hit the real timesheet."
    )
    _notify(
        "Heads up - AI guess went in unreviewed",
        f"{unreviewed_count} task(s) today were logged exactly as Claude"
        " guessed from your activity, with no edit. Worth a quick look on"
        " the real site.",
    )

  submit_result = _submit_timesheet()
  _log(f"Submit timesheet result: {submit_result}")
  if "not submitting" in submit_result.lower() or "could not find" in submit_result.lower():
    _notify("Timesheet NOT submitted", submit_result[:250])
  else:
    _notify("Timesheet submitted", submit_result[:250])


if __name__ == "__main__":
  main()
