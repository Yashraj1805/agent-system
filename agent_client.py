"""Shared HTTP client helpers for talking to the already-running `adk web`
server, used by every scheduled script (auto_clock_in, evening_clockout_check,
daily_audit, daily_upload).

Pulled out of each script because they all had near-identical
session-creation + /run POST code, and that POST intermittently comes back
as a transient 500 from the adk web server (observed repeatedly in
logs/auto_clock_in.log and logs/evening_clockout_check.log) with no retry -
a single hiccup meant the whole day's clock-in/clock-out silently failed.
Centralizing it means the retry-with-backoff fix only has to exist once.
"""

import time

import requests

BASE_URL = "http://127.0.0.1:8000"
APP_NAME = "web_task_agent"
USER_ID = "auto"

# Delays before each retry of a /run call that failed with a 5xx (server-side,
# likely transient) error. A 4xx is not retried - retrying the same bad
# request would just fail the same way.
RETRY_BACKOFF_SECONDS = (5, 15, 45)


def wait_for_server(startup_wait_seconds: int) -> bool:
  deadline = time.monotonic() + startup_wait_seconds
  while time.monotonic() < deadline:
    try:
      resp = requests.get(f"{BASE_URL}/list-apps", timeout=5)
      if resp.ok and APP_NAME in resp.json():
        return True
    except requests.RequestException:
      pass
    time.sleep(3)
  return False


def new_session_with_id(session_id: str) -> None:
  requests.post(
      f"{BASE_URL}/apps/{APP_NAME}/users/{USER_ID}/sessions/{session_id}",
      timeout=30,
  )


def new_session_auto_id() -> str:
  resp = requests.post(
      f"{BASE_URL}/apps/{APP_NAME}/users/{USER_ID}/sessions",
      json={},
      timeout=30,
  )
  resp.raise_for_status()
  return resp.json()["id"]


def run_message(session_id: str, text: str, log, timeout: int = 180):
  """POSTs a user message to /run, retrying transient 5xx failures with
  backoff.

  `log` is a callable (e.g. the caller's own _log function) used to record
  each retry attempt, so the existing per-script log files keep showing
  everything that happened rather than hiding retries.

  A retry after the FIRST attempt always runs on a brand-new session, never
  the one just given. Reason: if that attempt's connection dropped (a read
  timeout, or the adk web process restarting mid-request) AFTER Anthropic
  had already produced a tool_use block but BEFORE the result could be
  recorded, the session's stored history is left with a dangling tool_use
  and no matching tool_result - Anthropic then rejects every future request
  on that same session with a 400 (surfaced here as a 500), no matter how
  many times it's retried. This was a real, reproducible failure (see
  logs/daily_upload.log / adk_web.err.log around 2026-11-30 18:22 for the
  `tool_use ids were found without tool_result blocks` error) - retrying
  into the same poisoned session just burned the whole backoff budget on
  guaranteed repeats of the same error. The browser itself (persistent
  Playwright context in tools.py) is unaffected by any of this, since it
  lives outside the ADK session - a fresh session on retry loses nothing
  there.

  Returns (ok, events, error_summary):
    - ok=True, events=the parsed JSON event list, error_summary=""
    - ok=False, events=None, error_summary=human-readable failure reason
  """
  last_error = ""
  current_session_id = session_id
  for attempt, delay in enumerate((0,) + RETRY_BACKOFF_SECONDS, start=1):
    if delay:
      log(
          f"Retrying /run (attempt {attempt}/{len(RETRY_BACKOFF_SECONDS) + 1})"
          f" in {delay}s after: {last_error}"
      )
      time.sleep(delay)
      current_session_id = f"{session_id}-retry{attempt}"
      new_session_with_id(current_session_id)

    try:
      resp = requests.post(
          f"{BASE_URL}/run",
          json={
              "app_name": APP_NAME,
              "user_id": USER_ID,
              "session_id": current_session_id,
              "new_message": {"role": "user", "parts": [{"text": text}]},
          },
          timeout=timeout,
      )
    except requests.RequestException as exc:
      last_error = f"request error: {exc}"
      continue

    if resp.ok:
      return True, resp.json(), ""

    last_error = f"HTTP {resp.status_code} {resp.text[:300]}"
    if resp.status_code < 500:
      break  # not transient - retrying won't help

  return False, None, last_error


def extract_final_text(events: list) -> str:
  final_text = ""
  for event in events:
    for part in (event.get("content") or {}).get("parts", []):
      if part.get("text"):
        final_text = part["text"]
  return final_text


def extract_tool_result(events: list, tool_name: str) -> str | None:
  for event in events:
    for part in (event.get("content") or {}).get("parts", []):
      fn_response = part.get("functionResponse")
      if fn_response and fn_response.get("name") == tool_name:
        result = (fn_response.get("response") or {}).get("result")
        if result:
          return result
  return None
