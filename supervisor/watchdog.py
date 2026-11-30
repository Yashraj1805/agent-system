"""Standalone resource watchdog for the agent system.

Not an ADK agent - just a tight polling loop. Watches overall system
CPU/RAM plus the process tree spawned by `adk web` (Python + any
Node/Chromium/Playwright children) and raises alerts (log + desktop toast)
when thresholds are breached. Alert-only: it never kills or throttles
anything.
"""

import os
from pathlib import Path
import time

from dotenv import load_dotenv
import psutil

try:
  from winotify import Notification
except ImportError:  # non-Windows fallback, e.g. for local testing
  Notification = None

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

LOG_PATH = PROJECT_ROOT / "logs" / "supervisor.log"
CPU_THRESHOLD = float(os.environ.get("SUPERVISOR_CPU_THRESHOLD", 85))
RAM_THRESHOLD = float(os.environ.get("SUPERVISOR_RAM_THRESHOLD", 85))
SUSTAINED_SECONDS = float(os.environ.get("SUPERVISOR_SUSTAINED_SECONDS", 30))
POLL_SECONDS = float(os.environ.get("SUPERVISOR_POLL_SECONDS", 15))

_breach_started_at: dict[str, float] = {}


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
        app_id="Agent System Supervisor",
        title=title,
        msg=message,
        duration="long",
    ).show()
  except Exception as exc:  # noqa: BLE001 - never let a notify failure crash the loop
    _log(f"Failed to show toast notification: {exc}")


def _check_sustained(key: str, breached: bool) -> bool:
  """Returns True only once a condition has held continuously for SUSTAINED_SECONDS."""
  now = time.monotonic()
  if not breached:
    _breach_started_at.pop(key, None)
    return False
  started = _breach_started_at.setdefault(key, now)
  return (now - started) >= SUSTAINED_SECONDS


def _agent_system_process_tree() -> list[psutil.Process]:
  """Finds this machine's adk / Playwright / Node processes belonging to this project."""
  matches = []
  for proc in psutil.process_iter(["pid", "name", "cmdline"]):
    try:
      cmdline = " ".join(proc.info.get("cmdline") or [])
    except (psutil.NoSuchProcess, psutil.AccessDenied):
      continue
    if "adk" in cmdline.lower() or str(PROJECT_ROOT) in cmdline:
      matches.append(proc)
  return matches


def run() -> None:
  _log(
      "Supervisor started. Thresholds:"
      f" CPU>{CPU_THRESHOLD}%, RAM>{RAM_THRESHOLD}%,"
      f" sustained>={SUSTAINED_SECONDS}s, poll every {POLL_SECONDS}s."
  )
  while True:
    cpu = psutil.cpu_percent(interval=1)
    ram = psutil.virtual_memory().percent

    if _check_sustained("system_cpu", cpu > CPU_THRESHOLD):
      _log(f"ALERT: system CPU at {cpu:.0f}% for >= {SUSTAINED_SECONDS}s")
      _notify("High CPU usage", f"System CPU has been at {cpu:.0f}% for a while.")

    if _check_sustained("system_ram", ram > RAM_THRESHOLD):
      _log(f"ALERT: system RAM at {ram:.0f}% for >= {SUSTAINED_SECONDS}s")
      _notify("High memory usage", f"System RAM has been at {ram:.0f}% for a while.")

    tracked = _agent_system_process_tree()
    for proc in tracked:
      try:
        proc_cpu = proc.cpu_percent(interval=None)
        proc_ram = proc.memory_percent()
      except (psutil.NoSuchProcess, psutil.AccessDenied):
        continue
      key = f"proc_{proc.pid}"
      if _check_sustained(key, proc_cpu > CPU_THRESHOLD or proc_ram > RAM_THRESHOLD):
        _log(
            f"ALERT: process {proc.pid} ({proc.info.get('name')}) at"
            f" {proc_cpu:.0f}% CPU / {proc_ram:.0f}% RAM for >="
            f" {SUSTAINED_SECONDS}s"
        )
        _notify(
            "Agent process using heavy resources",
            f"{proc.info.get('name')} (pid {proc.pid}):"
            f" {proc_cpu:.0f}% CPU, {proc_ram:.0f}% RAM.",
        )

    time.sleep(POLL_SECONDS)


if __name__ == "__main__":
  run()
