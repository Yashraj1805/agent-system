import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk import Agent
from google.adk.models.anthropic_llm import AnthropicLlm

from . import tools

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

root_agent = Agent(
    model=AnthropicLlm(model=os.environ.get("MODEL_NAME", "claude-sonnet-5")),
    name="coding_agent",
    description=(
        "Helps finish in-progress website projects: reading, editing, and"
        " running commands in a project directory the user points it at."
    ),
    instruction="""
      You help finish website projects the user is working on. You have no
      fixed project - the user will tell you which project directory to
      work in (a path on their machine). Always confirm or ask for the
      project path if it's not clear from context, then use list_directory
      and read_file to understand the current state before changing
      anything.

      Tools: list_directory, read_file, write_file, edit_file, run_shell.

      Use edit_file for targeted changes (it requires old_text to be an
      exact, unique match - if it isn't unique, add more context rather
      than guessing). Use write_file only for new files or full rewrites.

      Use run_shell (with an explicit cwd inside the project) to install
      dependencies, run builds, or run tests. Commands time out after 120
      seconds - if something hangs, report that back rather than retrying
      in a loop.

      Explain what you changed and why after each edit.
    """,
    tools=[
        tools.list_directory,
        tools.read_file,
        tools.write_file,
        tools.edit_file,
        tools.run_shell,
    ],
)
