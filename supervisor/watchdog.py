"""Standalone resource watchdog for the agent system.

Not an ADK agent - just a tight polling loop. Watches overall system
CPU/RAM plus the process tree spawned by `adk web` (Python + any
Node/Chromium/Playwright children) and raises alerts (log + desktop toast)
when thresholds are breached.

Mostly alert-only (never kills or throttles for CPU/RAM), with one
deliberate exception: if `adk web` itself stops responding to HTTP (crashed,
hung, or killed), it restarts just that one process - every scheduled
script (auto_clock_in, daily_audit, etc.) depends on it being reachable at
all, so a dead adk web silently breaks the whole day until the next login
without this.
"""

import os
from pathlib import Path
import shutil
import site
import subprocess
import time

from dotenv import load_dotenv
import psutil
import requests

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

ADK_HEALTH_URL = "http://127.0.0.1:8000/list-apps"
ADK_HEALTH_TIMEOUT = 5
# Require several consecutive failed health checks before restarting - a
# single slow response under load shouldn't trigger a restart.
ADK_UNHEALTHY_STREAK_LIMIT = 3
# After a restart, give the fresh process time to actually boot (model
# loading, session storage init, etc.) before resuming health checks -
# otherwise the very next poll would see it as still "unhealthy" and
# restart it again in a loop.
POST_RESTART_GRACE_SECONDS = 60

_breach_started_at: dict[str, float] = {}
_adk_unhealthy_streak = 0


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


def _resolve_adk_exe() -> str | None:
  found = shutil.which("adk")
  if found:
    return found
  try:
    user_site = site.getusersitepackages()
    candidate = Path(user_site).parent / "Scripts" / "adk.exe"
    if candidate.exists():
      return str(candidate)
  except Exception:  # noqa: BLE001 - best-effort fallback, same as start_all.ps1's
    pass
  return None


def _adk_web_healthy() -> bool:
  try:
    resp = requests.get(ADK_HEALTH_URL, timeout=ADK_HEALTH_TIMEOUT)
    return resp.ok
  except requests.RequestException:
    return False


def _restart_adk_web() -> None:
  adk_exe = _resolve_adk_exe()
  if not adk_exe:
    _log("adk web looks unhealthy but couldn't locate adk.exe to restart it - is google-adk installed?")
    return

  # Clear out any surviving adk process first - a hung-but-alive process
  # would otherwise keep port 8000 bound and block the new one from starting.
  for proc in _agent_system_process_tree():
    try:
      if "adk" in " ".join(proc.cmdline()).lower():
        proc.kill()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
      continue

  log_path = PROJECT_ROOT / "logs" / "adk_web.log"
  err_path = PROJECT_ROOT / "logs" / "adk_web.err.log"
  with log_path.open("a", encoding="utf-8") as out, err_path.open("a", encoding="utf-8") as err:
    subprocess.Popen(
        [adk_exe, "web", "agents"],
        cwd=str(PROJECT_ROOT),
        stdout=out,
        stderr=err,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
  _log("adk web was unresponsive - restarted it automatically.")
  _notify(
      "Agent system auto-recovered",
      "adk web had stopped responding and was restarted automatically.",
  )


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

    global _adk_unhealthy_streak
    if _adk_web_healthy():
      _adk_unhealthy_streak = 0
    else:
      _adk_unhealthy_streak += 1
      _log(
          f"adk web health check failed ({_adk_unhealthy_streak}/"
          f"{ADK_UNHEALTHY_STREAK_LIMIT})."
      )
      if _adk_unhealthy_streak >= ADK_UNHEALTHY_STREAK_LIMIT:
        _restart_adk_web()
        _adk_unhealthy_streak = 0
        time.sleep(POST_RESTART_GRACE_SECONDS)
        continue

    time.sleep(POLL_SECONDS)


if __name__ == "__main__":
  run()
