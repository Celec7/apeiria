"""Enforce frozen lazy-import budgets for each top-level area."""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUDGETS = {"apeiria": 327, "tests": 520, "scripts": 1}
# The scripts allowance is rollback.py's guarded PyYAML fallback.


def _area(filename: str) -> str:
    """Return the top-level directory that owns one finding."""
    path = Path(filename)
    if not path.is_absolute():
        path = ROOT / path
    try:
        relative = path.resolve().relative_to(ROOT)
    except ValueError:
        relative = path
    return relative.parts[0] if len(relative.parts) > 1 else "."


def main() -> int:
    """Fail when PLC0415 findings exceed the frozen budget for their area."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "PLC0415",
            "--config",
            "lint.ignore = []",
            "--output-format",
            "json",
            ".",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if not result.stdout:
        sys.stderr.write(result.stderr)
        return 1
    findings = json.loads(result.stdout)
    counts = Counter(_area(finding["filename"]) for finding in findings)
    exceeded = {
        area: (count, BUDGETS.get(area, 0))
        for area, count in counts.items()
        if count > BUDGETS.get(area, 0)
    }
    if exceeded:
        lines = [
            f"{area}: {count} > {budget} (+{count - budget})"
            for area, (count, budget) in sorted(exceeded.items())
        ]
        sys.stderr.write(
            "lazy imports exceeded the frozen per-area budget:\n"
            + "\n".join(lines)
            + "\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
