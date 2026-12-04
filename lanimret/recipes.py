"""Save and load notebook sessions as plain Markdown (.md) recipes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass
class RecipeCell:
    """A single command cell stored in a Markdown recipe."""

    command: str
    title: str | None = None


@dataclass
class Recipe:
    """A notebook recipe consisting of ordered shell cells."""

    title: str
    cells: list[RecipeCell]
    cwd: str | None = None


_CWD_COMMENT_RE = re.compile(r"<!--\s*lanimret:cwd=(.+?)\s*-->")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_START_RE = re.compile(r"^```([a-zA-Z0-9_-]*)\s*$")
_SHELL_LANGS = {"", "bash", "sh", "zsh", "shell", "console"}


def dump_recipe_markdown(recipe: Recipe) -> str:
    """Serialize a Recipe into clean, human-readable Markdown."""
    lines: list[str] = [f"# {recipe.title}", ""]
    if recipe.cwd:
        lines.append(f"<!-- lanimret:cwd={recipe.cwd} -->")
        lines.append("")

    for idx, cell in enumerate(recipe.cells, start=1):
        cmd = cell.command.strip("\n")
        if not cmd.strip():
            continue
        heading = cell.title or f"Cell {idx}"
        lines.append(f"## {heading}")
        lines.append("```bash")
        lines.append(cmd)
        lines.append("```")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def load_recipe_markdown(markdown_text: str, default_title: str = "Untitled Recipe") -> Recipe:
    """Parse a Markdown document into a Recipe by extracting shell fenced code blocks."""
    title = default_title
    cwd: str | None = None
    cells: list[RecipeCell] = []

    current_heading: str | None = None
    in_fence = False
    fence_lang = ""
    fence_lines: list[str] = []

    for raw_line in markdown_text.splitlines():
        if not in_fence:
            cwd_match = _CWD_COMMENT_RE.search(raw_line)
            if cwd_match and cwd is None:
                cwd = cwd_match.group(1).strip()
                continue

            heading_match = _HEADING_RE.match(raw_line)
            if heading_match:
                level = len(heading_match.group(1))
                text = heading_match.group(2).strip()
                if level == 1 and title == default_title:
                    title = text
                else:
                    current_heading = text
                continue

            fence_match = _FENCE_START_RE.match(raw_line.strip())
            if fence_match:
                in_fence = True
                fence_lang = fence_match.group(1).lower()
                fence_lines = []
        else:
            if raw_line.strip() == "```":
                in_fence = False
                if fence_lang in _SHELL_LANGS:
                    cmd = "\n".join(fence_lines).strip("\n")
                    if cmd.strip():
                        cells.append(RecipeCell(command=cmd, title=current_heading))
                current_heading = None
                fence_lines = []
            else:
                fence_lines.append(raw_line)

    return Recipe(title=title, cells=cells, cwd=cwd)


def save_recipe_file(path: str | Path, recipe: Recipe) -> Path:
    """Write a Recipe to a Markdown file."""
    target = Path(path)
    target.write_text(dump_recipe_markdown(recipe), encoding="utf-8")
    return target


def load_recipe_file(path: str | Path) -> Recipe:
    """Read a Recipe from a Markdown file."""
    source = Path(path)
    text = source.read_text(encoding="utf-8")
    return load_recipe_markdown(text, default_title=source.stem)
