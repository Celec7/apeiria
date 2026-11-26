"""Render structured, paginated help images without a browser or remote assets."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFont

_FONT = Path(__file__).parent / "assets" / "NotoSansSC.ttf"
_WIDTH = 1000
_MARGIN = 64
_MAX_HEIGHT = 2800
_MAX_TITLE_LINES = 6


@dataclass(frozen=True)
class Block:
    """Keep a help element's semantic role through image layout."""

    kind: Literal["item", "group", "description", "entries", "section", "body", "hint"]
    text: str


@dataclass(frozen=True)
class Document:
    """Represent the same help content as accessible text and styled blocks."""

    title: str
    text: str
    blocks: tuple[Block, ...]


def _font(size: int, weight: str) -> ImageFont.FreeTypeFont:
    """Load a bundled Chinese font at the requested size and weight."""
    font = ImageFont.truetype(str(_FONT), size)
    font.set_variation_by_name(weight)
    return font


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    """Wrap every paragraph at measured glyph widths without losing characters."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for char in paragraph:
            candidate = current + char
            if current and font.getlength(candidate) > width:
                lines.append(current)
                current = char
            else:
                current = candidate
        lines.append(current)
    return lines


def images(document: Document) -> list[bytes]:
    """Render all help blocks, splitting oversized content across bounded pages."""
    fonts = {
        "title": _font(40, "SemiBold"),
        "item": _font(30, "SemiBold"),
        "group": _font(25, "SemiBold"),
        "section": _font(27, "SemiBold"),
        "description": _font(25, "Regular"),
        "entries": _font(24, "Medium"),
        "body": _font(25, "Regular"),
        "hint": _font(22, "Regular"),
    }
    colors = {
        "item": "#242638",
        "group": "#615094",
        "section": "#51417d",
        "description": "#626778",
        "entries": "#59478c",
        "body": "#343647",
        "hint": "#767789",
    }
    title_lines = _wrap(document.title, fonts["title"], _WIDTH - 2 * _MARGIN)
    if len(title_lines) > _MAX_TITLE_LINES:
        message = "Help title exceeds the image layout limit"
        raise ValueError(message)
    header = 90 + len(title_lines) * 50
    available = _MAX_HEIGHT - header - 66
    # Each item begins on its own visual row; continuation pages keep all lines.
    lines: list[tuple[str, str, int]] = []
    for block in document.blocks:
        if not block.text:
            continue
        spacing = 25 if block.kind in {"item", "group", "section"} else 7
        for index, line in enumerate(
            _wrap(block.text, fonts[block.kind], _WIDTH - 2 * _MARGIN - 32)
        ):
            lines.append((block.kind, line, spacing if index == 0 else 0))
    pages, heights = _paginate(lines, available)
    output_pages: list[bytes] = []
    for page, height in zip(pages, heights, strict=True):
        image = Image.new("RGB", (_WIDTH, max(250, height + header + 58)), "#f4f3f8")
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle(
            (18, 18, _WIDTH - 18, image.height - 18), 26, fill="white"
        )
        for index, title_line in enumerate(title_lines):
            draw.text(
                (_MARGIN, 44 + index * 50),
                title_line,
                font=fonts["title"],
                fill="#28253a",
            )
        draw.line(
            (_MARGIN, header - 24, _WIDTH - _MARGIN, header - 24),
            fill="#e5e2ed",
            width=2,
        )
        y = header - 8
        for kind, line, spacing in page:
            y += spacing
            if kind == "entries" and line:
                length = min(
                    int(fonts[kind].getlength(line)) + 28, _WIDTH - 2 * _MARGIN
                )
                draw.rounded_rectangle(
                    (_MARGIN, y, _MARGIN + length, y + 37), 10, fill="#f1eef9"
                )
                draw.text(
                    (_MARGIN + 14, y + 2), line, font=fonts[kind], fill=colors[kind]
                )
            else:
                draw.text((_MARGIN, y), line, font=fonts[kind], fill=colors[kind])
            y += 42
        target = BytesIO()
        image.save(target, format="PNG", optimize=True)
        output_pages.append(target.getvalue())
    return output_pages


def _paginate(
    lines: list[tuple[str, str, int]], available: int
) -> tuple[list[list[tuple[str, str, int]]], list[int]]:
    """Keep short groups together and split long blocks at line boundaries."""
    pages: list[list[tuple[str, str, int]]] = [[]]
    heights = [0]
    for index, (kind, line, block_spacing) in enumerate(lines):
        spacing = block_spacing
        line_height = 42 + spacing
        if kind in {"item", "section", "group"} and spacing:
            following = 0
            for next_index in range(index + 1, len(lines)):
                next_kind, _, next_spacing = lines[next_index]
                if next_kind in {"item", "section", "group"} and next_spacing:
                    break
                following += 42 + next_spacing
            group_height = line_height + following
            if group_height <= available and heights[-1] + group_height > available:
                pages.append([])
                heights.append(0)
        if heights[-1] + line_height > available and pages[-1]:
            pages.append([])
            heights.append(0)
            spacing = 0
            line_height = 42
        pages[-1].append((kind, line, spacing))
        heights[-1] += line_height
    return pages, heights
