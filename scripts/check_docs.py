"""Check documentation links, heading anchors, and the WebUI navigation map."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
CHECKED_FILES = (
    ROOT / "README.md",
    DOCS / "README.md",
    DOCS / "AGENTS.md",
    *sorted((DOCS / "architecture").glob("*.md")),
    *sorted((DOCS / "guides").glob("*.md")),
    *sorted((DOCS / "agents" / "notes" / "implemented").glob("*.md")),
    *sorted((DOCS / "agents" / "notes" / "archived").glob("*.md")),
    *sorted((DOCS / "agents" / "notes" / "rejected").glob("*.md")),
    ROOT / "webui" / "README.md",
    ROOT / "tests" / "README.md",
    ROOT / "tests" / "compat" / "README.md",
    ROOT / "tools" / "models" / "README.md",
)

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
FENCE = re.compile(r"```.*?```", re.DOTALL)
NAV_AREA = re.compile(r'value: "([^"]+)",\s*\n\s*label: "([^"]+)"')
NAV_PAGE = re.compile(r'\{\s*path: "([^"]+)",\s*label: "([^"]+)"\s*\}')
ROUTER_TITLE = re.compile(r'title: "([^"]+)"')
UI_SECTION = re.compile(r"^## 界面地图\s*$(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
STATIC_PAGES = {"独立会话"}


def slug(text: str) -> str:
    """Return the GitHub-style anchor for one heading."""
    text = text.strip().lower().replace("`", "")
    text = re.sub(r"[^\w\u4e00-\u9fff\- ]", "", text)
    return text.replace(" ", "-")


def anchors(markdown: str) -> set[str]:
    """Collect unique heading anchors, including duplicate suffixes."""
    result: set[str] = set()
    counts: dict[str, int] = {}
    for match in HEADING.finditer(FENCE.sub("", markdown)):
        title = re.sub(r"\s+#+\s*$", "", match.group(2)).strip()
        base = slug(title)
        if not base:
            continue
        count = counts.get(base, 0)
        counts[base] = count + 1
        result.add(base if count == 0 else f"{base}-{count}")
    return result


def check_links(path: Path) -> list[str]:
    """Check relative links and anchors in one Markdown file."""
    errors: list[str] = []
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    for match in LINK.finditer(text):
        target = match.group(1).strip("<>")
        if not target or target.startswith(("http://", "https://", "mailto:")):
            continue
        file_part, _, anchor = target.partition("#")
        if file_part:
            destination = (path.parent / file_part).resolve()
            if not destination.exists():
                errors.append(f"{path.relative_to(ROOT)}: missing link target {target}")
                continue
        else:
            destination = path
        if anchor and destination.is_file():
            expected = anchors(destination.read_text(encoding="utf-8"))
            if anchor not in expected:
                errors.append(
                    f"{path.relative_to(ROOT)}: missing anchor #{anchor} in {target}"
                )
    return errors


def navigation_labels() -> tuple[set[str], set[str]]:
    """Read area labels and page labels from the WebUI navigation source."""
    text = (ROOT / "webui" / "src" / "app" / "navigation.ts").read_text(
        encoding="utf-8"
    )
    areas = {match.group(2) for match in NAV_AREA.finditer(text)}
    pages = {match.group(2) for match in NAV_PAGE.finditer(text)}
    return areas, pages


def router_titles() -> set[str]:
    """Read static route titles such as WebChat and account pages."""
    text = (ROOT / "webui" / "src" / "app" / "router.ts").read_text(encoding="utf-8")
    return set(ROUTER_TITLE.findall(text))


def _ui_pages(cell: str) -> list[str]:
    """Split one page cell and drop the empty-value marker."""
    return [page for part in cell.split("、") if (page := part.strip()) and page != "—"]


def _ui_rows(section: str) -> list[tuple[str, str]]:
    """Read the area and page cells of the UI map table."""
    rows: list[tuple[str, str]] = []
    for line in section.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] in {"区域", "---"}:  # noqa: PLR2004
            continue
        rows.append((cells[0], cells[1]))
    return rows


def check_ui_map() -> list[str]:
    """Verify the UI map labels against navigation and router sources."""
    text = (DOCS / "README.md").read_text(encoding="utf-8")
    section = UI_SECTION.search(text)
    if section is None:
        return ["docs/README.md: missing 界面地图 section"]

    rows = _ui_rows(section.group(1))
    areas, pages = navigation_labels()
    known = pages | router_titles() | STATIC_PAGES
    map_areas = {area for area, _ in rows}
    map_pages = {page for _, cell in rows for page in _ui_pages(cell)}

    errors = [
        f"docs/README.md: unknown UI area label {area!r}"
        for area, _ in rows
        if area not in known
    ]
    errors.extend(
        f"docs/README.md: unknown UI page label {page!r}"
        for _, cell in rows
        for page in _ui_pages(cell)
        if page not in known
    )
    errors.extend(
        f"docs/README.md: UI map missing area {area!r}" for area in areas - map_areas
    )
    errors.extend(
        f"docs/README.md: UI map missing page {page!r}" for page in pages - map_pages
    )
    return errors


def main() -> int:
    """Run all documentation checks and return a process exit code."""
    errors: list[str] = []
    for path in CHECKED_FILES:
        if path.is_file():
            errors.extend(check_links(path))
    errors.extend(check_ui_map())
    if errors:
        for error in errors:
            sys.stderr.write(f"{error}\n")
        return 1
    sys.stdout.write(f"文档检查通过：{len(CHECKED_FILES)} 个文件\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
