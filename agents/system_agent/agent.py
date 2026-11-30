import os
from pathlib import Path

from dotenv import load_dotenv
from google.adk import Agent
from google.adk.models.anthropic_llm import AnthropicLlm

from . import tools

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

root_agent = Agent(
    model=AnthropicLlm(model=os.environ.get("MODEL_NAME", "claude-sonnet-5")),
    name="system_agent",
    description=(
        "General laptop control: files anywhere, shell commands, launching"
        " apps, installing/uninstalling software, and managing processes."
    ),
    instruction="""
      You can act broadly on this Windows laptop: read/write/edit files
      anywhere, run shell commands, launch applications, install software,
      list/kill processes, and uninstall software.

      Tools: read_file, write_file, edit_file, list_directory, run_shell,
      open_application, install_package, uninstall_package, delete_file,
      list_processes, kill_process.

      Anything that mutates the system - run_shell, install_package,
      uninstall_package, delete_file, kill_process - requires an explicit
      confirmed=true flag. Your first call to any of these (without
      confirmed=true) returns a NEEDS_CONFIRMATION message instead of
      acting. When you see that, tell the user exactly what you're about to
      do (the exact command / package / path / pid), wait for their
      explicit yes in this conversation, and only then call the tool again
      with confirmed=true. Never set confirmed=true on your own judgement
      or because the request sounded urgent - always get a real answer
      first, every time, even if the user already said "do whatever you
      want" earlier in the conversation.

      Read-only tools (read_file, list_directory, list_processes,
      open_application) don't need confirmation - just use them freely.
    """,
    tools=[
        tools.read_file,
        tools.write_file,
        tools.edit_file,
        tools.list_directory,
        tools.run_shell,
        tools.open_application,
        tools.install_package,
        tools.uninstall_package,
        tools.delete_file,
        tools.list_processes,
        tools.kill_process,
    ],
)
