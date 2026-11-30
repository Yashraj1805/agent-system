"""File I/O tools for the report agent, scoped to the project's reports/ dir
and to whatever source paths the user points it at."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = PROJECT_ROOT / "reports"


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


def write_report(filename: str, content: str) -> str:
  """Writes a report to the reports/ output directory.

  Args:
    filename: Name of the report file to create, e.g. "weekly-report.md".
    content: Full text content of the report.

  Returns:
    The absolute path the report was written to, or an error message.
  """
  REPORTS_DIR.mkdir(parents=True, exist_ok=True)
  target = REPORTS_DIR / filename
  try:
    target.write_text(content, encoding="utf-8")
    return f"Report written to {target}"
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error writing {target}: {exc}"


def list_directory(path: str) -> str:
  """Lists files in a directory, so you can find source data before reading it.

  Args:
    path: Absolute or relative path to the directory to list.

  Returns:
    A newline-separated list of entries, or an error message.
  """
  try:
    entries = sorted(p.name + ("/" if p.is_dir() else "") for p in Path(path).iterdir())
    return "\n".join(entries) if entries else "(empty directory)"
  except Exception as exc:  # noqa: BLE001 - report back to the agent
    return f"Error listing {path}: {exc}"
