"""Playwright-backed tools for driving the timesheet web app.

Uses a persistent browser profile (browser_profile/) so a login done once
manually is reused by every future automated run - no password needs to be
stored for normal day-to-day use.
"""

from datetime import datetime
import os
from pathlib import Path
import re

from playwright.async_api import async_playwright
from playwright.async_api import BrowserContext
from playwright.async_api import Page

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROFILE_DIR = PROJECT_ROOT / "browser_profile"
TIMESHEET_URL = os.environ.get(
    "TIMESHEET_URL",
    "https://your-timesheet-app.example.com/",
)
# Defaults to headless now that browser_profile/ already holds a saved login
# session - a visible Chromium window was only ever needed for that one-time
# manual login, and kept running headed on every automated run since cost
# real RAM (visible Chromium + GPU compositing) for no benefit, which lined
# up with the sustained 85%+ system RAM alerts in logs/supervisor.log. Set
# BROWSER_HEADLESS=false in .env temporarily if the saved session ever
# expires and a manual re-login is needed.
BROWSER_HEADLESS = os.environ.get("BROWSER_HEADLESS", "true").strip().lower() not in (
    "false",
    "0",
    "no",
)
SUBMIT_BUTTON_PATTERN = re.compile("add|submit|save|log", re.IGNORECASE)

_playwright = None
_context: BrowserContext | None = None
_page: Page | None = None


async def _get_page() -> Page:
  """Lazily starts (or reuses) a persistent browser context and returns its page."""
  global _playwright, _context, _page

  if _page is not None and not _page.is_closed():
    try:
      await _page.evaluate("1")  # cheap no-op - confirms the browser process is actually alive
      return _page
    except Exception:
      # is_closed() doesn't always catch a crashed/killed Chromium process
      # (e.g. OOM-killed under RAM pressure) - without this, every call
      # after a crash would keep throwing until someone manually restarted
      # adk web. Fall through and relaunch a fresh context instead.
      _page = None
      if _context is not None:
        try:
          await _context.close()
        except Exception:
          pass
        _context = None

  PROFILE_DIR.mkdir(parents=True, exist_ok=True)

  if _playwright is None:
    _playwright = await async_playwright().start()

  _context = await _playwright.chromium.launch_persistent_context(
      str(PROFILE_DIR),
      headless=BROWSER_HEADLESS,
      viewport={"width": 1366, "height": 900},
  )
  _page = _context.pages[0] if _context.pages else await _context.new_page()
  return _page


async def goto_timesheet() -> str:
  """Opens the timesheet web app in the browser.

  If this is the very first run, the browser window will show a login
  screen - log in manually once. The session is then saved and reused on
  every future call automatically.

  Returns:
    A short status string describing what is currently on screen.
  """
  page = await _get_page()
  await page.goto(TIMESHEET_URL, wait_until="domcontentloaded")
  await page.wait_for_timeout(1500)
  return await read_status()


async def clock_in() -> str:
  """Clicks the 'Clock In' button on the Daily Attendance & Timesheet page.

  Returns:
    A short status string describing the result (e.g. new shift status).
  """
  page = await _get_page()
  button = page.get_by_role("button", name="Clock In")
  if await button.count() == 0:
    return (
        "Could not find a 'Clock In' button on the current page. Current"
        f" status: {await read_status()}"
    )
  await button.first.click()
  await page.wait_for_timeout(1500)
  return f"Clicked Clock In. {await read_status()}"


async def clock_out() -> str:
  """Clicks the 'Clock Out' button on the Daily Attendance & Timesheet page.

  Returns:
    A short status string describing the result (e.g. new shift status).
  """
  page = await _get_page()
  button = page.get_by_role("button", name="Clock Out")
  if await button.count() == 0:
    return (
        "Could not find a 'Clock Out' button on the current page. Current"
        f" status: {await read_status()}"
    )
  await button.first.click()
  await page.wait_for_timeout(1500)
  return f"Clicked Clock Out. {await read_status()}"


async def select_dropdown(dropdown_index: int, option_text: str) -> str:
  """Selects an option in the Nth <select> dropdown on the page (0-indexed,
  in DOM order - e.g. on the Log Daily Task form, index 0 is Brand Focus and
  index 1 is Core Task Category). Use read_page first to see what's on
  screen before guessing indices.

  Args:
    dropdown_index: 0-based index of which dropdown on the page to use.
    option_text: Visible text of the option to select (partial match ok).

  Returns:
    A confirmation, or an error listing the available options.
  """
  page = await _get_page()
  selects = page.locator("select")
  count = await selects.count()
  if dropdown_index >= count:
    return f"Only {count} dropdown(s) found on this page - index {dropdown_index} is out of range."

  target = selects.nth(dropdown_index)
  try:
    await target.select_option(label=option_text)
    return f"Selected '{option_text}' in dropdown #{dropdown_index}."
  except Exception:  # noqa: BLE001 - fall back to fuzzy match below
    pass

  options = await target.locator("option").all_inner_texts()
  match = next((o for o in options if option_text.lower() in o.lower()), None)
  if not match:
    return f"No option matching '{option_text}' found. Available options: {options}"
  await target.select_option(label=match)
  return f"Selected '{match}' in dropdown #{dropdown_index}."


async def log_task(
    description: str,
    hours: float,
    brand_focus: str = "GT",
    core_task_category: str = "Automation & Chatbot Tasks",
) -> str:
  """Logs a daily task entry via the real Log Daily Task form: selects the
  two required dropdowns (Brand Focus, Core Task Category), fills the
  description and duration, submits, then VERIFIES the logged-hours total
  actually increased before reporting success - a plain "no error appeared"
  isn't trusted, since this form silently no-ops if a required dropdown is
  left unselected.

  Args:
    description: What was worked on.
    hours: Hours spent - converted to minutes for the duration field.
    brand_focus: One of GT, HH, ACR, Internal.
    core_task_category: One of the site's fixed categories, e.g. "AI Video &
      Editing Tasks", "Automation & Chatbot Tasks", "AI Engineer Intern
      Tasks", "Intern Tasks" - pick the closest match to the task.

  Returns:
    A status string. Only claims success if the page's logged-hours total
    actually went up after submitting.
  """
  page = await _get_page()

  before_text = await read_page()
  before_match = re.search(r"Logged\s*\(([\d.]+)\s*h\)", before_text, re.IGNORECASE)
  before_hours = float(before_match.group(1)) if before_match else None

  await select_dropdown(0, brand_focus)
  await select_dropdown(1, core_task_category)

  text_input = page.locator(
      "textarea, input[type='text']"
  ).filter(has_not=page.locator("[readonly]"))
  if await text_input.count() == 0:
    return f"Could not find a description field after selecting dropdowns. {await read_page()}"
  await text_input.first.fill(description)

  minutes = round(hours * 60)
  duration_button = page.get_by_role("button", name=re.compile(rf"^{minutes}m$"))
  if await duration_button.count() > 0:
    await duration_button.first.click()
  else:
    custom_duration = page.get_by_placeholder(re.compile("minute", re.IGNORECASE))
    if await custom_duration.count() == 0:
      custom_duration = page.locator("input[type='number']")
    if await custom_duration.count() == 0:
      return f"Could not find a duration input for {minutes} minutes. {await read_page()}"
    await custom_duration.first.fill(str(minutes))

  submit = page.get_by_role("button", name=re.compile("log task", re.IGNORECASE))
  if await submit.count() == 0:
    submit = page.get_by_role("button", name=SUBMIT_BUTTON_PATTERN)
  if await submit.count() == 0:
    return f"Could not find the submit button. {await read_page()}"
  await submit.first.click()
  await page.wait_for_timeout(2000)

  after_text = await read_page()
  after_match = re.search(r"Logged\s*\(([\d.]+)\s*h\)", after_text, re.IGNORECASE)
  after_hours = float(after_match.group(1)) if after_match else None

  entry = f"'{description}' ({hours}h, {brand_focus}/{core_task_category})"

  if before_hours is not None and after_hours is not None:
    if after_hours > before_hours:
      return f"Confirmed logged: {entry}. Total went from {before_hours}h to {after_hours}h."
    return (
        f"SUBMISSION LIKELY FAILED: logged total is still {after_hours}h"
        f" (was {before_hours}h) after submitting {entry} - a required field"
        f" may have been missed. {after_text[:600]}"
    )
  return f"Submitted {entry}, but could not verify the before/after totals. {after_text[:600]}"


async def submit_timesheet() -> str:
  """Clicks 'Submit Timesheet' to finalize today's timesheet - only if the
  page shows no "unaccounted hours" warning, i.e. today's hours are fully
  reconciled. Use this as the last step after logging all of today's tasks.

  Returns:
    A confirmation, or an explanation if it couldn't be submitted (still has
    an hours gap, or the button wasn't found).
  """
  page = await _get_page()
  text = await read_page()
  if "unaccounted" in text.lower():
    return (
        "Not submitting: the page still shows an 'unaccounted hours'"
        f" warning - today's hours aren't fully reconciled yet. {text[:500]}"
    )

  button = page.get_by_role("button", name=re.compile("submit timesheet", re.IGNORECASE))
  if await button.count() == 0:
    return f"Could not find a 'Submit Timesheet' button on the current page. {await read_page()}"
  await button.first.click()
  await page.wait_for_timeout(1500)
  return f"Submitted today's timesheet. {await read_page()}"


async def read_status() -> str:
  """Reads a short summary of the current page state.

  Returns:
    Visible text useful for confirming shift status and logged hours.
  """
  page = await _get_page()
  try:
    body_text = await page.locator("body").inner_text(timeout=3000)
  except Exception as exc:  # noqa: BLE001 - surface to the agent, don't crash
    return f"Could not read page state: {exc}"
  # 800 chars was too short for pages with a multi-field form (e.g. the
  # Log Daily Task form's description/hours fields and submit button live
  # past that cutoff) - 4000 comfortably covers a full dashboard page while
  # still keeping responses reasonably sized.
  return " ".join(body_text.split())[:4000]


async def login() -> str:
  """Logs into the timesheet site using TIMESHEET_USERNAME/TIMESHEET_PASSWORD
  from .env, if a login form is currently on screen. Use this after a
  "session expired"/"invalid session" error, or when goto_timesheet shows a
  login screen instead of the dashboard.

  Returns:
    A status string confirming the login attempt's result, or an
    explanation if credentials are missing or no login form was found.
  """
  username = os.environ.get("TIMESHEET_USERNAME")
  password = os.environ.get("TIMESHEET_PASSWORD")
  if not username or not password:
    return (
        "No TIMESHEET_USERNAME/TIMESHEET_PASSWORD set in .env - cannot"
        " auto-login. Ask the user to log in manually in the browser."
    )

  page = await _get_page()
  id_field = page.get_by_label(re.compile("employee.?id", re.IGNORECASE))
  if await id_field.count() == 0:
    id_field = page.locator("input[type='text'], input[type='email']")
  pw_field = page.locator("input[type='password']")

  if await id_field.count() == 0 or await pw_field.count() == 0:
    return f"Could not find a login form on the current page. {await read_page()}"

  await id_field.first.fill(username)
  await pw_field.first.fill(password)

  submit = page.get_by_role(
      "button", name=re.compile("sign in|log in|login", re.IGNORECASE)
  )
  if await submit.count() > 0:
    await submit.first.click()
  else:
    await pw_field.first.press("Enter")

  await page.wait_for_timeout(2000)
  return f"Attempted login as '{username}'. {await read_page()}"


async def logout() -> str:
  """Logs out of the timesheet site, if a logout control is currently
  visible. Use this before login() when recovering from a broken/expired
  session, to clear stale state first.

  Returns:
    A status string confirming logout, or noting none was found.
  """
  page = await _get_page()
  control = page.get_by_text(re.compile("log ?out|sign ?out", re.IGNORECASE))
  if await control.count() == 0:
    return f"Could not find a logout control on the current page. {await read_page()}"
  await control.first.click()
  await page.wait_for_timeout(1500)
  return f"Logged out. {await read_page()}"


async def get_shift_summary() -> str:
  """Reads today's clock-in time and total logged hours from the timesheet,
  and computes the gap between elapsed time and hours already logged.

  All the arithmetic here is done in code (not left to the caller to guess),
  so the elapsed/gap numbers are exact. Use this for end-of-day task audits.

  Returns:
    A structured summary: current time, clock-in time + elapsed hours,
    hours already logged vs. target, the unaccounted gap if any, and the
    raw page text for anything the regexes above didn't catch.
  """
  page = await _get_page()
  await page.goto(TIMESHEET_URL, wait_until="domcontentloaded")
  await page.wait_for_timeout(1200)

  # The dashboard landing page only shows weekly totals - the actual
  # clock-in time and today's TOTAL LOGGED figure live on the Daily
  # Timesheet Log sub-page.
  daily_log_link = page.get_by_text("Daily Timesheet Log", exact=False)
  if await daily_log_link.count() > 0:
    await daily_log_link.first.click()
    await page.wait_for_timeout(1500)

  text = await read_page()

  now = datetime.now()
  lines = [f"Current time: {now.strftime('%I:%M %p')}"]

  elapsed_hours = None
  clock_in_match = re.search(r"Clocked in:\s*([\d:]+\s*[AP]M)", text, re.IGNORECASE)
  if clock_in_match:
    clock_in_str = clock_in_match.group(1).strip()
    for fmt in ("%I:%M:%S %p", "%I:%M %p"):
      try:
        parsed = datetime.strptime(clock_in_str, fmt)
        break
      except ValueError:
        parsed = None
    if parsed:
      clock_in_dt = now.replace(
          hour=parsed.hour, minute=parsed.minute, second=parsed.second, microsecond=0
      )
      elapsed_hours = round((now - clock_in_dt).total_seconds() / 3600, 2)
      lines.append(f"Clocked in at: {clock_in_str} (elapsed: {elapsed_hours} hrs)")
    else:
      lines.append(f"Found a clock-in time ('{clock_in_str}') but couldn't parse it.")
  else:
    lines.append("Could not find a clock-in time on the page - may not be clocked in today.")

  logged_hours = None
  target_hours = None
  logged_match = re.search(r"Logged\s*\(([\d.]+)\s*h\)", text, re.IGNORECASE)
  target_match = re.search(r"Target:\s*([\d.]+)\s*h", text, re.IGNORECASE)
  if logged_match:
    logged_hours = float(logged_match.group(1))
    target_hours = float(target_match.group(1)) if target_match else None
    target_note = f"/{target_hours}" if target_hours is not None else ""
    lines.append(f"Logged so far today: {logged_hours}{target_note} hrs")
  else:
    lines.append("Could not find a logged-hours figure on the page.")

  if elapsed_hours is not None and logged_hours is not None:
    gap = round(elapsed_hours - logged_hours, 2)
    if gap > 0.15:
      lines.append(f"Unaccounted gap (elapsed - logged): {gap} hrs")
    else:
      lines.append("No meaningful gap - logged hours already cover elapsed time.")

  lines.append(f"Raw page text: {text}")
  return "\n".join(lines)


# --- General-purpose browser tools (not limited to the timesheet site) ---


async def goto(url: str) -> str:
  """Navigates the browser to any URL.

  Args:
    url: Full URL to open (any website, not just the timesheet site).

  Returns:
    A short summary of the resulting page.
  """
  page = await _get_page()
  await page.goto(url, wait_until="domcontentloaded")
  await page.wait_for_timeout(1500)
  return await read_page()


async def click(text: str) -> str:
  """Clicks any visible button, link, or element matching the given text.

  Args:
    text: Visible text (or partial text) of the element to click, e.g.
      "Monthly KPIs" or "Leaves & Calendar".

  Returns:
    A short summary of the resulting page state, or an error if nothing
    matched.
  """
  page = await _get_page()
  locator = page.get_by_text(text, exact=False)
  if await locator.count() == 0:
    return f"Could not find anything matching '{text}'. {await read_page()}"
  await locator.first.click()
  await page.wait_for_timeout(1200)
  return f"Clicked '{text}'. {await read_page()}"


async def fill(label: str, value: str) -> str:
  """Fills an input/textarea identified by its visible label or placeholder.

  Args:
    label: Label or placeholder text identifying the field.
    value: Text to type into it.

  Returns:
    A confirmation, or an error if the field wasn't found.
  """
  page = await _get_page()
  for locator in (
      page.get_by_label(label, exact=False),
      page.get_by_placeholder(label, exact=False),
  ):
    if await locator.count() > 0:
      await locator.first.fill(value)
      return f"Filled '{label}' with '{value}'."
  return (
      f"Could not find a field labeled/placeholder-matching '{label}'."
      f" {await read_page()}"
  )


async def read_page() -> str:
  """Reads a short summary of whatever page is currently open.

  Works on any website, not just the timesheet site.
  """
  return await read_status()
