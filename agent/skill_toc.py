"""Render a preloaded skill as a table of contents instead of its body.

A preload used to paste the whole ``SKILL.md`` into the system prompt - 125 KB
(~31k tokens) for the six-skill Aphrodite bundle, paid by every worker before
it opens a file. This map carries what a reader needs to decide and to navigate
- name, description, every heading with its line span, the supporting-file
paths - and leaves the prose on disk, where ``read_file`` opens one section and
``skill_view`` opens the whole skill.

Line numbers are the contract. They are the same 1-based numbering
``read_file`` uses, computed from the file's own text: ``skill_view`` with
``preprocess=False`` returns the file byte-for-byte (verified against
``wc -l``), so ``offset``/``limit`` taken from this map land exactly on the
section the map named.

Two escapes from the map are deliberate:

* a skill shorter than its own map (``_TOC_MIN_BYTES``) is rendered in full -
  headings plus instructions would cost more than the body they replace;
* a skill with fewer than two headings has no map worth drawing, so it is
  rendered in full as well.

``skills.preload_format: full`` restores body injection for every skill.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

__all__ = ["TOC_FORMATS", "Heading", "headings", "render_skill_toc", "toc_available", "toc_format"]

# A skill smaller than this is smaller than its own map: render the body.
_TOC_MIN_BYTES = 1200

# ATX headings only (``## Title``); setext underlines are not used in this
# library's skills and guessing at them would put false anchors in the map.
_HEADING_RE = re.compile(r"^[ \t]{0,3}(#{2,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_H1_RE = re.compile(r"^[ \t]{0,3}#[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")

TOC_FORMATS = ("toc", "full")


@dataclass(frozen=True)
class Heading:
    """One section anchor: ATX level, 1-based line in SKILL.md, display title."""

    level: int
    line: int
    title: str


def _body_start(lines: Sequence[str]) -> int:
    """Index of the first body line, skipping a leading YAML frontmatter block."""
    if not lines or lines[0].strip() != "---":
        return 0
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return index + 1
    return 0  # unterminated frontmatter: treat the whole file as body


def headings(content: str) -> list[Heading]:
    """Section anchors in *content*, ignoring frontmatter and fenced code.

    Fenced blocks are skipped because a skill that documents a script carries
    ``# comment`` lines at column 0, and a map that promises a section where
    there is a shell comment sends the reader to the wrong line.
    """
    lines = content.splitlines()
    start = _body_start(lines)
    found: list[Heading] = []
    fence: str | None = None
    for index in range(start, len(lines)):
        line = lines[index]
        fence_match = _FENCE_RE.match(line)
        if fence is not None:
            if fence_match and fence_match.group(1)[0] == fence[0] and len(fence_match.group(1)) >= len(fence):
                fence = None
            continue
        if fence_match:
            fence = fence_match.group(1)
            continue
        match = _HEADING_RE.match(line)
        if match:
            found.append(Heading(len(match.group(1)), index + 1, match.group(2).strip()))
    if not found:
        # A skill written as one flat H1 body: the H1s are the only anchors.
        for index in range(start, len(lines)):
            match = _H1_RE.match(lines[index])
            if match:
                found.append(Heading(1, index + 1, match.group(1).strip()))
    return found


def toc_format(skills_cfg: dict[str, Any] | None) -> str:
    """``skills.preload_format`` as ``toc`` or ``full``; unset means ``toc``.

    Unknown values fall back to ``toc`` rather than silently inlining a body:
    the map is always readable, a typo'd mode should not restore the cost.
    """
    raw = str((skills_cfg or {}).get("preload_format") or "toc").strip().lower()
    return "full" if raw in {"full", "body", "inline"} else "toc"


def toc_available(content: str) -> bool:
    """True when a map is cheaper and more useful than the body itself."""
    if len(content.encode("utf-8")) < _TOC_MIN_BYTES:
        return False
    return len(headings(content)) >= 2


def _span(index: int, anchors: Sequence[Heading], total_lines: int) -> tuple[int, int]:
    """``(start, line_count)`` for the section at *index*, to the next anchor."""
    start = anchors[index].line
    end = anchors[index + 1].line - 1 if index + 1 < len(anchors) else total_lines
    return start, max(1, end - start + 1)


def render_skill_toc(
    loaded_skill: dict[str, Any],
    skill_dir: Path | None,
    activation_note: str,
    extra_parts: Sequence[str] = (),
) -> str:
    """Build the preload message for one skill: map first, body on demand."""
    content = str(loaded_skill.get("content") or "")
    lines = content.splitlines()
    total_lines = len(lines)
    anchors = headings(content)
    name = str(loaded_skill.get("name") or (skill_dir.name if skill_dir else "skill"))
    description = str(loaded_skill.get("description") or "").strip()
    # Absolute first: ``path`` is skills-dir-relative, and read_file would resolve
    # it against the session cwd. The map's whole value is a ready-made read_file
    # call, so the path it prints has to be one.
    skill_md = str(Path(skill_dir) / "SKILL.md") if skill_dir else str(loaded_skill.get("path") or "")

    title = f"Skill: {name}" + (f" - {description}" if description else "")
    parts = [
        activation_note,
        "",
        title,
        f"File: {skill_md} ({total_lines} lines, {len(content.encode('utf-8'))} bytes)",
        "",
        "Sections (line range, then the heading):",
    ]
    for index, anchor in enumerate(anchors):
        start, count = _span(index, anchors, total_lines)
        parts.append(f"  {start}-{start + count - 1}  {'#' * anchor.level} {anchor.title}")
    parts += ["", *extra_parts]
    parts += [
        "",
        "How to use this map:",
        f'- Read one section: read_file("{skill_md}", offset=<start>, limit=<span>)',
        f'- Read the whole skill: skill_view(name="{name}")',
        f'- Read a supporting file: skill_view(name="{name}", file_path="<path>") or read_file("<absolute path>")',
        "- The map is not the rules. A section you have not read is a section you do not know:"
        " read the section you are about to act on before acting.",
    ]
    return "\n".join(parts)
