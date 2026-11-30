"""The nested AGENTS.md index: a document's declared header, its purpose line, and the walk's prunes.

Split out of ``prompt_builder.py``, which reached its file-length cap: nothing here depends on the prompt
assembly around it, so the index can be parsed and rendered without importing that module.
"""

import logging
import subprocess
from pathlib import Path
from typing import Any, Optional

from agent.skill_utils import yaml_load
from hermes_yaml import YAMLError

logger = logging.getLogger(__name__)


def describe_document(path: Path) -> str:
    """The description a document declares, else its first heading, else ''.

    One reader for the inventory the prompt shows: a document that carries front matter speaks for
    itself, and one that does not is described by the heading a person wrote first.
    """
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return ""
    return _agents_md_purpose(head, _agents_md_frontmatter(head))


def _strip_yaml_frontmatter(content: str) -> str:
    """Drop optional ``---`` YAML frontmatter so only the markdown body is injected."""
    content = content.lstrip("\ufeff")
    end = content.find("\n---", 3) if content.startswith("---") else -1
    return (content[end + 4:].lstrip("\n") or content) if end != -1 else content


_NESTED_PURPOSE_MAX_CHARS = 120


def _frontmatter_scalar(fields: dict[str, Any], key: str) -> str:
    """A declared front-matter string as ONE prompt line, or "" when it declares nothing usable.

    Whitespace is collapsed because the purpose is a single bullet: a ``|`` block scalar carrying a
    newline would open a section of its own inside the index. A non-string (YAML 1.1 reads a bare
    ``on``/``off`` as a boolean) is no declaration at all.
    """
    value = fields.get(key)
    return " ".join(value.split()) if isinstance(value, str) else ""


def _frontmatter_skills(fields: dict[str, Any]) -> tuple[str, ...]:
    """The declared ``skills`` as a tuple of names: a flow list, or one comma-separated string."""
    declared = fields.get("skills")
    if isinstance(declared, str):
        declared = declared.split(",")
    if not isinstance(declared, list):
        return ()
    return tuple(name for name in (str(item).strip() for item in declared
                                   if isinstance(item, (str, int, float))) if name)


def _agents_md_frontmatter(head: str) -> dict[str, Any]:
    """The leading ``---`` block of *head* as a mapping; ``{}`` when absent, unterminated or malformed.

    ``skill_utils.parse_frontmatter`` fits the common case but degrades to ``key: value`` line splitting
    on bad YAML, which would put a half-parsed ``description: [unclosed`` on the index line. A document
    whose metadata cannot be parsed is described by its heading instead — never by a parse artifact, and
    never by raising into the prompt build.
    """
    text = head.lstrip("\ufeff")
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() in ("---", "...")), None)
    if end is None:
        return {}
    try:
        parsed = yaml_load("\n".join(lines[1:end]))
    except YAMLError as exc:  # a bad header must cost the document its description, not its index line
        logger.debug("Ignoring malformed AGENTS.md frontmatter: %s", exc)
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _agents_md_purpose(head: str, fields: Optional[dict[str, Any]] = None) -> str:
    """What the index shows for a document: its declared description, else its first heading or line.

    A ``description`` in the front matter is used VERBATIM and uncapped — the author wrote that sentence
    to say what the document is for, and a 120-character cut would drop the half that says when to read
    it. The cap stays for documents that declare nothing, where the heading is arbitrary prose. Declared
    ``skills`` ride along so a reader sees which skills the document maps without opening it.

    This is the only part of a nested document that reaches the prompt, so it is flattened to one line.
    Front matter and a leading HTML comment (``<!-- pkg/AGENTS.md -->``) are skipped: they say nothing
    about what the document is for.
    """
    fields = _agents_md_frontmatter(head) if fields is None else fields
    purpose = _frontmatter_scalar(fields, "description")
    if not purpose:
        for line in _strip_yaml_frontmatter(head).splitlines():
            text = line.strip()
            if not text or text == "---" or (text.startswith("<!--") and text.endswith("-->")):
                continue
            purpose = (text.lstrip("#").strip() if text.startswith("#") else text)[:_NESTED_PURPOSE_MAX_CHARS]
            break
    skills = _frontmatter_skills(fields)
    return f"{purpose} [skills: {', '.join(skills)}]" if skills else purpose


def _nested_prune_names() -> frozenset:
    """The shared search prune list plus ``Target``: a Rust workspace capitalises its build tree, so on
    a case-sensitive host ``Target/`` is not ``target/`` and would otherwise be walked."""
    from agent.search_policy import SEARCH_PRUNE_DIR_NAMES
    return SEARCH_PRUNE_DIR_NAMES | {"Target"}


def _git_ignored_paths(root: Path, paths: list[Path]) -> set[Path]:
    """The subset of *paths* git ignores, by git's own rules — never a second ignore matcher.

    ``-c core.fsmonitor=false`` is the same override ``tools/file_operations_search.py`` uses: git
    would otherwise run whatever program the searched repo's own config names. One batched call; a
    host without git, or a directory git refuses to inspect, contributes nothing and the name-based
    prune still applies.
    """
    if not paths:
        return set()
    relative = [path.relative_to(root).as_posix() for path in paths]
    try:
        proc = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(root), "check-ignore", "--stdin", "-z"],
            input="\0".join(relative) + "\0", capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git check-ignore unavailable under %s: %s", root, exc)
        return set()
    if proc.returncode not in (0, 1):  # 1 is git's "nothing here is ignored", not a failure
        logger.debug("git check-ignore failed under %s (exit %s): %s", root, proc.returncode, proc.stderr.strip())
        return set()
    return {root / name for name in proc.stdout.split("\0") if name}
