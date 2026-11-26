"""List implemented and archived ADRs as a temporary Markdown index."""

import argparse
import re
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTES = ROOT / "docs/agents/notes"
SECTIONS = ("implemented", "archived")
TITLE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
DATE = re.compile(r"^(?:\*\*Date:\*\*|-\s*Date:)\s*(\d{4}-\d{2}-\d{2})", re.MULTILINE)
STATUS = re.compile(r"^(?:\*\*Status:\*\*|-\s*Status:)\s*(.+?)\s*$", re.MULTILINE)
SUPERSEDED = re.compile(
    r"^(?:\*\*Superseded by:\*\*|-\s*Superseded by:)\s*(.+?)\s*$",
    re.MULTILINE,
)
LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def _field(text: str, pattern: re.Pattern[str]) -> str:
    """Return the first captured metadata field, or an empty string."""
    match = pattern.search(text)
    return match.group(1) if match else ""


def _plain(value: str) -> str:
    """Strip Markdown links and emphasis from one table cell."""
    value = LINK.sub(r"\1", value)
    return " ".join(value.replace("**", "").split())


def _rows() -> Iterator[tuple[str, str, str, str]]:
    """Read date, title, status and successor from each ADR file."""
    for section in SECTIONS:
        for path in sorted((NOTES / section).glob("*.md")):
            if not path.name[:4].isdigit():
                continue
            text = path.read_text(encoding="utf-8")
            title = _plain(_field(text, TITLE))
            date = _field(text, DATE) or path.name[:10]
            status = (_plain(_field(text, STATUS)) or section).rstrip(".")
            superseded = _plain(_field(text, SUPERSEDED))
            yield date, title, status, superseded


def _markdown(rows: list[tuple[str, str, str, str]]) -> str:
    """Render the temporary index with the newest records first."""
    lines = ["| 日期 | 标题 | 状态 | 被取代 |", "| --- | --- | --- | --- |"]
    for date, title, status, superseded in sorted(
        rows, key=lambda row: (row[0], row[1]), reverse=True
    ):
        lines.append(f"| {date} | {title} | {status} | {superseded} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Write the index to stdout or an explicitly requested file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the table to this file")
    args = parser.parse_args(argv)
    content = _markdown(list(_rows()))
    if args.out is None:
        sys.stdout.write(content)
    else:
        args.out.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
