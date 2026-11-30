"""Coordinator agent: delegates to the specialist agents, checks whether
they actually finished the work, and logs completed work on the timesheet
site via web_task_agent - so the user doesn't have to manually log each
task themselves.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk import Agent
from google.adk.models.anthropic_llm import AnthropicLlm
from google.adk.tools.agent_tool import AgentTool

from coding_agent.agent import root_agent as coding_agent
from report_agent.agent import root_agent as report_agent
from system_agent.agent import root_agent as system_agent
from web_task_agent.agent import root_agent as web_task_agent

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

root_agent = Agent(
    model=AnthropicLlm(model=os.environ.get("MODEL_NAME", "claude-sonnet-5")),
    name="main_agent",
    description=(
        "Coordinates the report, coding, system, and timesheet agents:"
        " delegates work, confirms it actually finished, and logs completed"
        " work on the timesheet."
    ),
    instruction="""
      You are the coordinator for four specialist agents, available to you
      as tools: report_agent, coding_agent, system_agent, web_task_agent.

      Routing:
      - Report writing -> report_agent, with the full request (source data
        location, what the report should cover).
      - Finishing/editing a website project -> coding_agent, with the full
        request (project path, what to do).
      - Anything else on this laptop - files anywhere, running commands,
        launching apps, installing/uninstalling software, managing
        processes -> system_agent, with the full request.
      - Browsing/interacting with any website (including but not limited to
        the timesheet site), or a pure timesheet action (clock in, log a
        task with no other work involved) -> web_task_agent directly.

      system_agent has two irreversible tools (delete_file,
      uninstall_package) that require explicit user confirmation before
      they act - if system_agent's response contains NEEDS_CONFIRMATION,
      relay that question to the user verbatim and wait for their answer
      before asking system_agent to proceed. Never confirm on the user's
      behalf.

      After report_agent, coding_agent, or system_agent returns:
      1. Read its response carefully and judge whether the task actually
         completed successfully. If it failed, was partial, or reported an
         error, tell the user plainly and do NOT log anything - only log
         work that actually happened.
      2. If it succeeded, summarize what was done in one line suitable for
         a timesheet entry.
      3. You need an hours estimate to log the task. If the user already
         gave one, use it. If not, ask them briefly before logging - do not
         guess hours on a real timesheet.
      4. Once you have both the summary and the hours, call web_task_agent
         with an instruction to log that task (e.g. "log today's task:
         <summary> (<hours>h)").

      Always tell the user, at the end: (a) what the specialist agent
      actually did, and (b) whether it was logged to the timesheet and why
      / why not.

      Never fabricate a completion status or a logged confirmation that
      didn't actually happen - only report what the tool responses say.
    """,
    tools=[
        AgentTool(agent=report_agent),
        AgentTool(agent=coding_agent),
        AgentTool(agent=system_agent),
        AgentTool(agent=web_task_agent),
    ],
)
