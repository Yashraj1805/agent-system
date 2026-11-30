# Agent System

Six local agents, built on [google/adk-python](https://github.com/google/adk-python) + Claude:

- **main_agent** — coordinator. Delegates to the specialist agents below, checks whether the work
  actually finished, and logs it on the timesheet for you. **This is the tab to use day-to-day.**
- **web_task_agent** — general browser-automation agent. Clocks in / logs tasks on the timesheet
  site, auto-recovers from expired sessions (logout + login), and can navigate/click/fill on any
  other section of that site or on any other website.
- **report_agent** — writes reports on demand from data you point it at.
- **coding_agent** — helps finish website projects; you give it a project path per request.
- **system_agent** — general laptop control: files anywhere, shell commands, launching apps,
  installing/uninstalling software, listing/killing processes. See **Safety model** below.
- **supervisor/watchdog.py** — watches CPU/RAM and this system's own processes (alert-only, no auto-kill
  for resource usage), **plus auto-restarts `adk web` itself** if it stops responding to HTTP for 3
  consecutive health checks - every scheduled script depends on it being reachable, so a crashed/hung
  adk web used to silently break the whole day until the next login.
Shift hours are **10:00 AM-6:30 PM**.

- **auto_clock_in.py** — runs at every Windows login/unlock, but only actually does anything inside a
  **10:00 AM-6:00 PM window** (enforced in the code itself, not just by the scheduler - a login/unlock
  outside that window is a no-op, even though the trigger fires regardless of time). Also runs on a
  separate `AgentSystem-MorningClockInRetry` Scheduled Task every 15 minutes across that same window, as
  a safety net - not just for laptops that wake from sleep, but for the whole window being missed if
  the laptop was locked/off right at shift start: the scheduled task has `StartWhenAvailable` set, so a
  tick that couldn't fire (no interactive session at that moment) runs as soon as you next unlock,
  instead of being silently skipped for the day. (This window used to be a tight, no-catch-up
  9:00-10:30 AM - `clockin_confirmed_date.txt` going stale for several days running was the symptom of
  that gap.) Within the window it further skips the actual Claude call unless the laptop was used in
  the last 2 minutes (`win32api.GetLastInputInfo`) and today isn't already confirmed clocked-in
  (tracked in `logs/clockin_confirmed_date.txt`, verified via `get_shift_summary`'s raw page read, not
  the LLM's narrated reply) - so a normal day costs one or two Claude calls, not dozens. If the status
  already shows Clocked In, it cross-verifies that's genuine (not a stale display) by logging out and
  back in for a fresh read before deciding whether to actually clock in. If the saved session has
  expired, it logs back in using `TIMESHEET_USERNAME`/`TIMESHEET_PASSWORD` from `.env`.
- **task_log_reminder.py** (4:00 PM daily, via Task Scheduler) — if nothing has been logged yet
  today, sends a toast nudging you to log progressively instead of letting it all pile up for the
  6:00 PM audit. Stays silent if you've already logged at least one task. Never touches the
  timesheet itself - read-only check via `get_shift_summary`.
- **evening_clockout_check.py** (6:30 PM daily, via Task Scheduler) — checks whether today's hours
  are fully logged first; if there's still a meaningful unaccounted gap, it does **not** clock out
  and instead notifies you to log the remaining tasks. Only clocks out once hours are reconciled.
- **daily_audit.py** (6:00 PM daily, via Task Scheduler) — reads today's clock-in time and logged
  hours, computes the gap, and writes a draft `Desktop\Timesheet Review\YYYY-MM-DD.xlsx` (right on
  your Desktop, not buried in the project folder) for you to check/edit, plus a toast reminder. If
  there's a gap, it also asks Claude to turn today's Activity Timeline into a suggested one-line task
  description and pre-fills it into the sheet (clearly labeled "AI-suggested" in the Action column) -
  you still have until 6:20 PM to edit or replace it, but **whatever text is in that cell at 6:20 PM
  is what gets logged to the real timesheet**, edited or not.
- **daily_upload.py** (6:20 PM daily, via Task Scheduler) — reads that (possibly edited) sheet, logs
  every real task row to the timesheet, then submits the timesheet if the hours are fully reconciled.
- **activity_tracker.py** — runs continuously, passively logging which application/window is in the
  foreground throughout the day with timestamps, so you don't have to remember what you did from
  memory at 6:00 PM. Feeds the "Activity Timeline" tab in the daily review sheet.
- **agent_client.py** — shared helper (used by all four scheduled scripts above) for talking to the
  `adk web` server: session creation plus a `/run` POST that retries with backoff (5s/15s/45s) on a
  transient 5xx before giving up, instead of failing the whole day's clock-in/out on one hiccup (this
  was a real, repeated failure mode - see `logs/auto_clock_in.log` / `logs/evening_clockout_check.log`
  history for "500 Internal Server Error" entries from before this existed).

## First-time setup

1. Install dependencies:
   ```
   pip install -r requirements.txt
   playwright install chromium
   ```
2. Copy `.env.example` to `.env` and fill in your `ANTHROPIC_API_KEY`. Optionally also fill in
   `TIMESHEET_USERNAME`/`TIMESHEET_PASSWORD` so the system can log itself back in automatically
   whenever the saved browser session expires.
3. Temporarily set `BROWSER_HEADLESS=false` in `.env` (day-to-day runs default to headless to save
   RAM - see **Notes** below - but the very first login needs a visible window).
4. Run `.\start_all.ps1`.
5. Open `http://localhost:8000`, pick `web_task_agent`, and say "open the timesheet site". A visible
   browser window opens — log in manually **once**. The session is saved in `browser_profile/` and
   reused automatically on every future run.
6. Set `BROWSER_HEADLESS` back to `true` in `.env` and restart (`.\stop_all.ps1` then `.\start_all.ps1`).

## Day-to-day use

Open `http://localhost:8000`. Most of the time, use the **`main_agent`** tab and just describe what
you need — it figures out which specialist to call and logs the timesheet entry itself once the work
is actually done:

- "generate a weekly report from C:\path\to\data, 1 hour" — calls report_agent, then logs it.
- "in C:\path\to\my-site, add a contact form to the homepage, 2 hours" — calls coding_agent, then logs it.
- "install VS Code" / "what's using all my RAM right now" / "delete this old folder" — calls system_agent.
- If you don't give an hours estimate, main_agent will ask before logging rather than guessing.
- If the specialist agent fails or only partially finishes, main_agent tells you and does **not**
  log anything.

You can still talk to the specialists directly if you want to skip the coordinator:

- `web_task_agent`: "clock in", "log today's task: fixed the login bug, 3 hours", or for anything
  else on the site: "go to Monthly KPIs and tell me what it shows" — or even a different website
  entirely: "go to <url> and tell me what's on the page".
- `report_agent`: tell it what report you need and where the source data is — reports land in `reports/`.
- `coding_agent`: tell it which project directory to work in and what to do.
- `system_agent`: tell it what you want done on the laptop directly.

## Full day cycle

Shift hours: **10:00 AM-6:30 PM**.

1. **10:00 AM-6:00 PM** — `auto_clock_in.py` checks status (via login/unlock and/or the 15-min retry
   task, which catches up on a missed morning thanks to `StartWhenAvailable`). If it looks like you're
   already clocked in, it logs out and back in first to force a fresh, verified read (guards against a
   stale "Clocked In" display that isn't actually true) - only then decides whether to clock in for
   real. Outside this window it's a no-op no matter what triggers it.
2. **4:00 PM** — `task_log_reminder.py` nudges you if nothing's logged yet today.
3. **6:00 PM** — `daily_audit.py` builds the review sheet (gap + Activity Timeline).
4. **6:20 PM** — `daily_upload.py` logs whatever you filled in, then submits the timesheet if fully
   reconciled.
5. **6:30 PM** — `evening_clockout_check.py` checks whether hours are still fully reconciled. If a
   gap remains (e.g. you didn't fill the sheet in time, or logged more work after 6:20), it does
   **not** clock out - it notifies you instead. Only once there's no gap does it clock out.

All scheduled steps run even on battery power (see below) and are safe to trigger manually for
testing - but note that manually asking `web_task_agent` to check/clock-in outside of `auto_clock_in.py`
bypasses the 10 AM-6 PM window entirely, so a manual test at the wrong time of day can genuinely
clock you in/out for real. (This actually happened once during development - see git history / prior
conversation if curious how it was caught and fixed. It also happened again when `start_all.ps1` was
restarted mid-afternoon after the window was widened from the original 9:00-10:30 AM - restarting the
service itself fires `auto_clock_in.py` once immediately, and the wider window meant that one-off run
genuinely clocked in rather than being a no-op. Worth remembering if you ever restart mid-shift and
don't want that side effect: stop `auto_clock_in.py`'s own process, if it's still running, before it
reaches the server, or just expect it to run.)

## Daily task audit/upload workflow

Every weekday at **6:00 PM**, `daily_audit.py` reads your actual clock-in time and today's logged
hours from the timesheet, computes the gap (elapsed since clock-in minus hours already logged), and
writes `Desktop\Timesheet Review\YYYY-MM-DD.xlsx` — right on your Desktop for easy access:

- Row 1 always shows what's *already* logged on the site (don't re-enter it).
- Row 2 is the gap, with a `<describe what you worked on for this time>` placeholder and the exact
  gap hours — fill in what you actually did.
- Two extra blank rows if you want to split the gap across multiple tasks.

The workbook also has an **Activity Timeline** tab: `activity_tracker.py` runs all day in the
background, polling the foreground window every 30s and recording a new row only when the
app/window actually changes (so it stays a readable list of "block of time on one thing" segments,
not a firehose). Consecutive segments in the same app separated by a short gap (≤5 min) get merged.
Use this tab to see exactly what you were doing and when, instead of reconstructing your day from
memory — then translate it into the actual task description(s) in the "Today" tab.

Privacy note: the activity timeline only ever writes to a local `activity_logs/YYYY-MM-DD.csv` on
this machine — nothing leaves your laptop — but window titles can contain things like document names
or email subjects, so treat that folder like any other personal log (it's gitignored).

You get a toast notification when the sheet is ready. **Edit the "Today" tab before 6:20 PM.** At
6:20 PM, `daily_upload.py` reads it, logs every row you filled in (skipping the info row and any
untouched placeholder), then calls `submit_timesheet` — which only actually submits if there's no
"unaccounted hours" warning left; otherwise it tells you why it didn't submit.

All five scheduled tasks are registered under Task Scheduler as `AgentSystem-MorningClockInRetry`
(10:00 AM, every 15 min for 8 hours), `AgentSystem-TaskLogReminder` (4:00 PM), `AgentSystem-DailyAudit`
(6:00 PM), `AgentSystem-DailyUpload` (6:20 PM), and `AgentSystem-EveningClockOut` (6:30 PM). **They're configured to run even on battery
power, and to catch up if missed** (`Set-ScheduledTask ... -Settings (New-ScheduledTaskSettingsSet
-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable)`) — Windows' default
scheduled-task settings silently skip a task entirely for the day if the laptop is unplugged, or not
in an interactive logged-on session, at trigger time, which is exactly the kind of "why didn't this
run" surprise worth knowing about if you ever recreate these tasks. `StartWhenAvailable` is what turns
a missed trigger into "runs the moment you unlock" instead of "silently skipped for the whole day."

## Safety model (system_agent)

`system_agent` can act broadly on your laptop, but a handful of tools are **gated**: `run_shell`,
`install_package`, `uninstall_package`, `delete_file`, and `kill_process` all require an explicit
`confirmed=true` flag. The *first* call to any of them (without that flag) doesn't do anything — it
returns a `NEEDS_CONFIRMATION` message describing exactly what it's about to do. The agent is
instructed to relay that to you in plain language and wait for a real "yes" before calling the tool
again with `confirmed=true`. This applies every time, even mid-conversation, even if you'd earlier
said "do whatever you want" — there's no way to pre-authorize these five actions in bulk.

Read-only tools (`read_file`, `list_directory`, `list_processes`, `open_application`) run immediately,
no confirmation needed.

## Auto-start at login

A shortcut named `Agent System.lnk` is already in your Startup folder
(`shell:startup`) and runs `start_all.ps1` (hidden window) automatically
whenever you log into Windows. That in turn starts `adk web`, the supervisor,
`auto_clock_in.py` (which waits for the server to be ready, then clocks
you in, re-logging-in first if needed), and `activity_tracker.py`. Delete
the shortcut if you ever want to stop auto-starting.

## Stopping everything

```
.\stop_all.ps1
```

Or check `logs\adk_web.pid` / `logs\watchdog.pid` and `Stop-Process -Id <pid>` manually.

## Logs

- `logs\adk_web.log` / `.err.log` — the ADK web server's own output.
- `logs\watchdog.out.log` / `.err.log` — the supervisor's stdout/stderr.
- `logs\supervisor.log` — structured alert log (high CPU/RAM, etc.). You'll also get a Windows
  toast notification when something crosses a threshold.
- `logs\auto_clock_in.log` — result of each automatic clock-in attempt, plus a toast notification.
- `logs\task_log_reminder.log` — what the 4 PM reminder check found each day.
- `logs\daily_audit.log` / `logs\daily_upload.log` / `logs\evening_clockout_check.log` — what the
  6:00/6:20/6:30 PM runs actually did.
- `logs\activity_tracker.out.log` / `.err.log` — the tracker's own stdout/stderr (not your activity
  data itself - that's in `activity_logs\YYYY-MM-DD.csv`).

Thresholds are configurable in `.env` (`SUPERVISOR_CPU_THRESHOLD`, `SUPERVISOR_RAM_THRESHOLD`,
`SUPERVISOR_SUSTAINED_SECONDS`, `SUPERVISOR_POLL_SECONDS`).

## Notes / current limitations

- `agents/web_task_agent/tools.py`'s `_get_page()` **self-heals** if the browser process dies (crash,
  OOM-kill under RAM pressure, etc.): it does a cheap liveness check before reusing the cached page,
  and relaunches a fresh context on failure instead of throwing on every call until adk web itself is
  restarted.
- The Playwright/Chromium browser runs **headless by default** (`BROWSER_HEADLESS=true` in `.env`) -
  it only ever needed a visible window for the one-time manual login, and the saved session in
  `browser_profile/` covers every automated run after that. Running it headed every day was pure
  wasted RAM (a visible Chromium window + GPU compositing vs. `chrome-headless-shell`'s much smaller
  footprint), and lined up with the sustained 85-90%+ system RAM alerts in `logs\supervisor.log`. Set
  it back to `false` temporarily only if the saved session ever expires and you need to see the
  browser to log in again. Note: even headless, this system's own Chromium is a small slice of total
  RAM - if alerts keep firing, check what else is running (browsers, multiple editor windows, etc.)
  via the supervisor's per-process alerts or Task Manager.
- The supervisor is **alert-only** — it never kills or throttles anything. If you later want it to
  auto-restart a hung agent, that's a deliberate follow-up, not something it does today.
- The web agent's timesheet shortcuts (`clock_in`, `log_task`) use hand-written Playwright selectors
  matched to the current UI. If that UI changes noticeably, `agents/web_task_agent/tools.py` may need
  small updates — but the general `goto`/`click`/`fill` tools should keep working regardless since
  they match by visible text, not fixed selectors.
- No project path is hardcoded for the coding agent — give it a path each time, or ask to make it
  the default for a given conversation.
- `main_agent` only logs work it routed itself (report_agent / coding_agent / system_agent calls). If
  you talk to those specialists directly instead of through main_agent, nothing gets auto-logged —
  use `web_task_agent` yourself in that case.
- `system_agent`'s always-on background presence means anything reachable at `localhost:8000` can, in
  principle, ask it to do things — the confirmation gate on destructive actions is the safety net,
  since the server itself isn't behind any authentication.
- `log_task`'s Core Task Category dropdown selection has occasionally not taken effect on a second
  call within the same browser session (the entry still logs with the right description/hours, just
  sometimes under the previous category) - worth double-checking the category on the real site after
  logging, until this is root-caused.
- The site itself has shown its own total-vs-itemized-entries mismatches (e.g. TOTAL LOGGED showing
  more than the sum of visible entries) unrelated to anything this system did - if you see this,
  check the real site directly before assuming it's a bug here.
