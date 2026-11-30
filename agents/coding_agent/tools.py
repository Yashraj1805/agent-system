"""File and shell tools for helping finish in-progress website projects.

No project path is hardcoded - the user supplies the working directory for
whatever project they're pointing the agent at, per request.
"""

import subprocess
from pathlib import Path

SHELL_TIMEOUT_SECONDS = 120


def read_file(path: str) -> str:
  """Reads and returns the text contents of a file.

  Args:
    path: Absolute or relative path to the file to read.

  Returns:
    The file's text contents, or an error message if it could not be read.
  """
  try:
    return Path(path).read_text(encoding="utf-8", errors="replace")
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error reading {path}: {exc}"


def write_file(path: str, content: str) -> str:
  """Creates or overwrites a file with the given content.

  Args:
    path: Absolute or relative path to the file to write.
    content: Full text content to write.

  Returns:
    A confirmation message, or an error message if the write failed.
  """
  try:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {target}"
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error writing {path}: {exc}"


def edit_file(path: str, old_text: str, new_text: str) -> str:
  """Replaces one exact occurrence of old_text with new_text in a file.

  Args:
    path: Absolute or relative path to the file to edit.
    old_text: Exact text to find. Must appear exactly once in the file.
    new_text: Text to replace it with.

  Returns:
    A confirmation message, or an error message describing what went wrong
    (e.g. old_text not found, or found more than once).
  """
  try:
    target = Path(path)
    original = target.read_text(encoding="utf-8")
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error reading {path}: {exc}"

  count = original.count(old_text)
  if count == 0:
    return f"old_text not found in {path} - no changes made."
  if count > 1:
    return (
        f"old_text appears {count} times in {path} - refusing to guess"
        " which one. Include more surrounding context to make it unique."
    )

  target.write_text(original.replace(old_text, new_text), encoding="utf-8")
  return f"Edited {path}"


def list_directory(path: str) -> str:
  """Lists files in a directory.

  Args:
    path: Absolute or relative path to the directory to list.

  Returns:
    A newline-separated list of entries, or an error message.
  """
  try:
    entries = sorted(
        p.name + ("/" if p.is_dir() else "") for p in Path(path).iterdir()
    )
    return "\n".join(entries) if entries else "(empty directory)"
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error listing {path}: {exc}"


def run_shell(command: str, cwd: str) -> str:
  """Runs a shell command in a specific project directory and returns its output.

  Use this for things like installing dependencies, running builds, or
  running tests inside one of the website projects. Commands time out after
  120 seconds so a hung process cannot block the agent indefinitely - the
  supervisor also watches this process tree for excess CPU/RAM.

  Args:
    command: The shell command to run.
    cwd: The project directory to run it in. Required - never runs at the
      filesystem root.

  Returns:
    Combined stdout/stderr output (truncated), or a timeout/error message.
  """
  if not cwd or not Path(cwd).is_dir():
    return f"cwd '{cwd}' is not a valid directory - refusing to run."

  try:
    result = subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=SHELL_TIMEOUT_SECONDS,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return f"exit code {result.returncode}\n{output[-4000:]}"
  except subprocess.TimeoutExpired:
    return f"Command timed out after {SHELL_TIMEOUT_SECONDS}s and was killed."
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error running command: {exc}"
