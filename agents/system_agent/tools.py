"""General laptop-control tools: files anywhere, shell commands, launching
apps, installing/uninstalling software, and process management.

delete_file and uninstall_package are irreversible, so they require an
explicit confirmed=True flag - the first call without it returns a
NEEDS_CONFIRMATION message instead of acting, so the agent has to relay the
question to the user and get a real answer before it can proceed.
"""

from pathlib import Path
import os
import shutil
import subprocess

import psutil

SHELL_TIMEOUT_SECONDS = 120
INSTALL_TIMEOUT_SECONDS = 300
UNINSTALL_TIMEOUT_SECONDS = 180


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
    A confirmation message, or an error describing what went wrong.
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


def run_shell(command: str, cwd: str | None = None, confirmed: bool = False) -> str:
  """Runs a shell command anywhere on the laptop.

  Args:
    command: The shell command to run.
    cwd: Directory to run it in. Defaults to your home folder if omitted.
    confirmed: Must be True. Only set this after the user has explicitly
      confirmed, in this conversation, that they want this exact command run.

  Returns:
    A NEEDS_CONFIRMATION message if not yet confirmed, otherwise combined
    stdout/stderr output (truncated), or a timeout/error message.
  """
  if not confirmed:
    return (
        f"NEEDS_CONFIRMATION: about to run '{command}'. Ask the user to"
        " explicitly confirm this exact command, then call this tool again"
        " with confirmed=true."
    )

  working_dir = cwd or str(Path.home())
  if not Path(working_dir).is_dir():
    return f"cwd '{working_dir}' is not a valid directory - refusing to run."

  try:
    result = subprocess.run(
        command,
        shell=True,
        cwd=working_dir,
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


def open_application(path_or_name: str) -> str:
  """Opens an application, file, or folder using Windows' default handler
  (equivalent to double-clicking it).

  Args:
    path_or_name: Path to an .exe/file/folder, or a plain app name Windows
      can resolve (e.g. "notepad", "explorer", "calc").

  Returns:
    A confirmation or error message.
  """
  try:
    os.startfile(path_or_name)  # noqa: S606 - explicit user-directed launch
    return f"Launched '{path_or_name}'."
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error launching '{path_or_name}': {exc}"


def install_package(name: str, confirmed: bool = False) -> str:
  """Installs a Windows application via winget (Windows Package Manager).

  Args:
    name: Package name or winget id, e.g. "Google Chrome" or "vscode".
    confirmed: Must be True. Only set this after the user has explicitly
      confirmed, in this conversation, that they want this exact package
      installed.

  Returns:
    A NEEDS_CONFIRMATION message if not yet confirmed, otherwise winget's
    output, or an error/timeout message.
  """
  if not confirmed:
    return (
        f"NEEDS_CONFIRMATION: about to install '{name}'. Ask the user to"
        " explicitly confirm this exact package, then call this tool again"
        " with confirmed=true."
    )
  try:
    result = subprocess.run(
        [
            "winget", "install", name, "--silent",
            "--accept-package-agreements", "--accept-source-agreements",
        ],
        capture_output=True,
        text=True,
        timeout=INSTALL_TIMEOUT_SECONDS,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return f"exit code {result.returncode}\n{output[-3000:]}"
  except subprocess.TimeoutExpired:
    return f"winget install timed out after {INSTALL_TIMEOUT_SECONDS}s."
  except FileNotFoundError:
    return "winget is not available on this system."
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error installing '{name}': {exc}"


def uninstall_package(name: str, confirmed: bool = False) -> str:
  """Uninstalls a Windows application via winget. Irreversible.

  Args:
    name: Package name or winget id to uninstall.
    confirmed: Must be True. Only set this after the user has explicitly
      confirmed, in this conversation, that they want to uninstall this
      exact package.

  Returns:
    A NEEDS_CONFIRMATION message if not yet confirmed, otherwise winget's
    output.
  """
  if not confirmed:
    return (
        f"NEEDS_CONFIRMATION: uninstalling '{name}' is irreversible. Ask the"
        " user to explicitly confirm they want to uninstall this exact"
        " package, then call this tool again with confirmed=true."
    )
  try:
    result = subprocess.run(
        ["winget", "uninstall", name, "--silent"],
        capture_output=True,
        text=True,
        timeout=UNINSTALL_TIMEOUT_SECONDS,
    )
    output = (result.stdout or "") + (result.stderr or "")
    return f"exit code {result.returncode}\n{output[-3000:]}"
  except subprocess.TimeoutExpired:
    return f"winget uninstall timed out after {UNINSTALL_TIMEOUT_SECONDS}s."
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error uninstalling '{name}': {exc}"


def delete_file(path: str, confirmed: bool = False) -> str:
  """Permanently deletes a file or folder (recursively). Irreversible.

  Args:
    path: Absolute path to the file or folder to delete.
    confirmed: Must be True. Only set this after the user has explicitly
      confirmed, in this conversation, that they want to delete this exact
      path.

  Returns:
    A NEEDS_CONFIRMATION message if not yet confirmed, otherwise the result.
  """
  target = Path(path)
  if not confirmed:
    kind = "folder" if target.is_dir() else "file"
    return (
        f"NEEDS_CONFIRMATION: deleting the {kind} '{path}' is irreversible."
        " Ask the user to explicitly confirm this exact path, then call"
        " this tool again with confirmed=true."
    )
  try:
    if target.is_dir():
      shutil.rmtree(target)
    else:
      target.unlink()
    return f"Deleted {path}"
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error deleting {path}: {exc}"


def list_processes() -> str:
  """Lists running processes with PID, memory%, and name (top 40 by memory).

  Returns:
    A newline-separated listing, most memory-hungry first.
  """
  rows = []
  for proc in psutil.process_iter(["pid", "name", "memory_percent"]):
    try:
      rows.append(proc.info)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
      continue
  rows.sort(key=lambda r: r.get("memory_percent") or 0, reverse=True)
  lines = [
      f"{r['pid']:>7}  {r.get('memory_percent', 0):5.1f}%mem  {r.get('name')}"
      for r in rows[:40]
  ]
  return "\n".join(lines)


def kill_process(pid: int, confirmed: bool = False) -> str:
  """Terminates a running process by PID.

  Args:
    pid: Process ID to terminate.
    confirmed: Must be True. Only set this after the user has explicitly
      confirmed, in this conversation, that they want this exact process
      terminated.

  Returns:
    A NEEDS_CONFIRMATION message if not yet confirmed, otherwise a
    confirmation or error message.
  """
  if not confirmed:
    return (
        f"NEEDS_CONFIRMATION: about to terminate process {pid}. Ask the user"
        " to explicitly confirm, then call this tool again with"
        " confirmed=true."
    )
  try:
    psutil.Process(pid).terminate()
    return f"Terminated process {pid}."
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error terminating process {pid}: {exc}"
