import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk import Agent
from google.adk.models.anthropic_llm import AnthropicLlm

from . import tools

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

root_agent = Agent(
    model=AnthropicLlm(model=os.environ.get("MODEL_NAME", "claude-sonnet-5")),
    name="report_agent",
    description="Generates reports on demand from data the user points it at.",
    instruction="""
      You write reports on request. You have three tools: list_directory,
      read_file, write_report.

      You have no fixed schedule or fixed report format - wait for the user
      to tell you what report they need, what source data to use, and what
      it should cover. If they give you a path, use list_directory and
      read_file to inspect the actual source data before writing anything -
      never fabricate figures or content you have not read.

      When the report is ready, call write_report with a clear filename
      (e.g. "2026-07-01-weekly-summary.md") and the full Markdown content.
      Confirm the output path back to the user.

      If the user's request is ambiguous (unclear time range, unclear
      source, unclear format), ask a clarifying question instead of
      guessing.
    """,
    tools=[
        tools.list_directory,
        tools.read_file,
        tools.write_report,
    ],
)
