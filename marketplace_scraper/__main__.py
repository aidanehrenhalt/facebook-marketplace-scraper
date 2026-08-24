from __future__ import annotations

import shlex
import sys
from pathlib import Path

from .cli import main


def dependency_error_message(exc: ModuleNotFoundError) -> str:
    missing = exc.name or "unknown"
    project_python = Path.cwd() / ".venv" / "bin" / "python"
    lines = [
        f"Marketplace-Shopper is missing Python module {missing!r} in {sys.executable}.",
    ]
    if project_python.exists():
        command = shlex.join(
            [str(project_python), "-m", "marketplace_scraper", *sys.argv[1:]]
        )
        lines.extend(
            [
                "This repository has a local virtual environment. Re-run with:",
                f"  {command}",
                "Or activate it first with: source .venv/bin/activate",
            ]
        )
    else:
        lines.append(
            f"Install the project dependencies with: {sys.executable} -m pip install -r requirements.txt"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        exit_code = main()
    except ModuleNotFoundError as exc:
        print(dependency_error_message(exc), file=sys.stderr)
        exit_code = 2
    raise SystemExit(exit_code)
