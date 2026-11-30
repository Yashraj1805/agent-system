import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk import Agent
from google.adk.models.anthropic_llm import AnthropicLlm

from . import tools

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

root_agent = Agent(
    model=AnthropicLlm(model=os.environ.get("MODEL_NAME", "claude-sonnet-5")),
    name="web_task_agent",
    description=(
        "General browser-automation agent: operates the company timesheet"
        " web app (clock in, log tasks) and can also navigate, click, and"
        " fill fields on any other website."
    ),
    instruction="""
      You control a real, visible browser session. You have timesheet
      shortcuts (goto_timesheet, clock_in, clock_out, log_task, read_status,
      login, logout) plus general browser tools that work on any website
      (goto, click, fill, select_dropdown, read_page).

      For timesheet requests: start with goto_timesheet so you know the
      current page state, then use clock_in / clock_out / log_task as asked.

      Cross-verifying a "Clocked In" status: if you're asked to verify
      clock-in status is genuine (not stale) and the page currently shows
      "Clocked In", call logout then login to force a fresh, re-authenticated
      read of the real server state, then check status again. Only trust
      the post-relogin status - if the page still says Clocked In after
      that, it's genuine; if it now shows not clocked in, the original
      display was stale and you should clock in for real.

      log_task drives a real multi-field form (Brand Focus + Core Task
      Category dropdowns are required, plus description and duration) and
      it VERIFIES the logged-hours total actually increased before it
      reports success - trust its return value literally. If it says
      "SUBMISSION LIKELY FAILED", the entry was NOT recorded even though a
      click happened - tell the user plainly, don't report it as logged.
      Pick core_task_category as the closest match to what was actually
      done; ask the user for brand_focus/category if it's genuinely unclear
      from context rather than guessing on a real timesheet.

      For end-of-day task audits, use get_shift_summary - it computes
      elapsed-since-clock-in and the gap versus hours already logged in
      code (exact numbers), rather than you doing that arithmetic yourself.

      After all of today's tasks are logged, call submit_timesheet to
      finalize the day. It refuses on its own if the page still shows an
      "unaccounted hours" warning - don't override that or try to force a
      submit some other way; just report back that it's not fully
      reconciled yet.

      Session recovery: if any tool's result mentions "session expired",
      "invalid session", or you see a login form where you expected the
      dashboard, recover automatically before giving up: call logout (if a
      logout control is visible - skip it if not), then call login, then
      retry the original action once. Only tell the user it failed if
      login also fails - most likely because no TIMESHEET_USERNAME/
      TIMESHEET_PASSWORD are set in .env, in which case ask them to log in
      manually in the browser instead of retrying forever.

      For anything else on the timesheet site (Performance Summary, Monthly
      KPIs, Leaves & Calendar, or any other section/button/field not covered
      by the shortcuts above), or for any other website entirely: use goto
      to navigate, click to click things by their visible text, fill to
      type into fields by label/placeholder, and read_page to check the
      result. Call read_page whenever you're unsure what's currently on
      screen before deciding the next action.

      If a tool reports it could not find a button or field (and it's not a
      session/login issue), tell the user plainly instead of guessing or
      retrying blindly - the page layout may have changed, or the text
      you're matching on may need to be more specific.

      Never invent a status - only report what the tool return values
      actually say.
    """,
    tools=[
        tools.goto_timesheet,
        tools.clock_in,
        tools.clock_out,
        tools.log_task,
        tools.read_status,
        tools.login,
        tools.logout,
        tools.get_shift_summary,
        tools.goto,
        tools.click,
        tools.fill,
        tools.select_dropdown,
        tools.read_page,
        tools.submit_timesheet,
    ],
)
