"""Per-file manifest of the context/instruction files behind the ``/context`` "Rules" figure.

Read-only: enumerates the same candidates ``build_context_files_prompt`` loads (through
``agent.prompt_builder.discover_context_files`` — one discovery walk, so the listing cannot drift from the
prompt) and reports, per file, its size and whether it was loaded, truncated over the context-file cap,
shadowed by a higher-priority context type, blocked by the injection scan (or, for the user's own SOUL.md,
flagged but loaded), empty/unreadable, skipped by the containment check, or suppressed by the install-tree guard. Nothing here builds a prompt or touches the truncation-warning ContextVar, so it
is free of cache impact.

Approximations (the manifest re-derives, it does not re-render): the truncation check sizes the rendered
``## label`` section, and the AGENTS.md directory-chain cap (applied to the merged chain after per-file caps)
is not modelled. A document's YAML header is dropped before it is injected, so it is dropped before the
section is measured here too — the size reported is the text the prompt receives.
A nested AGENTS.md file is reported as ``indexed``: the prompt lists its path and purpose line and never its
body, so its size here is the purpose line's — what the prompt actually receives — and ``loaded`` is False.
Its declared ``name`` and ``skills`` ride along as separate keys, because the purpose line already carries
them and a caller that wants the pieces should not have to split the sentence.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent import prompt_builder as _pb
from agent.model_metadata import estimate_tokens_rough

# The kinds whose YAML header the builder strips before the body is injected (``prompt_builder``).
_FRONTMATTER_STRIPPED_KINDS = frozenset({"hermes_md", "agents_md", "claude_md"})

# status -> (glyph, note shown after the token count; "" = none)
_STATUS_DISPLAY = {
    "loaded": ("✓", ""),
    "truncated": ("◐", "truncated — over context_file_max_chars"),
    "indexed": ("≡", "listed in the prompt index — body not loaded; read it with read_file"),
    "shadowed": ("○", "not loaded — higher-priority context type wins"),
    "blocked": ("✗", "not loaded — blocked by the prompt-injection scan"),
    "flagged": ("⚠", "loaded — matched prompt-injection pattern(s); review the file"),
    "empty": ("○", "not loaded — empty file"),
    "unreadable": ("✗", "not loaded — could not be read"),
    "skipped": ("✗", "not loaded — resolves outside the project or to a protected file"),
    "suppressed": ("○", "not loaded — cwd fell back to the Hermes install tree"),
}


def _entry(label: str, path: Path, content: str, status: str) -> dict[str, Any]:
    return {
        "label": label, "path": str(path), "chars": len(content), "est_tokens": estimate_tokens_rough(content),
        "loaded": status in ("loaded", "truncated", "capped", "flagged"), "status": status,
    }


def _empty_status(path: Path) -> str:
    """A file the builder read as "" is either genuinely empty or unreadable (permissions, timeout)."""
    try:
        return "unreadable" if path.stat().st_size > 0 else "empty"
    except OSError:
        return "unreadable"


def _loaded_status(content: str, rendered_len: int, max_chars: int, user_authored: bool = False) -> str:
    """Same scan the builder runs (``_scan_context_content``): a hit replaces a project file with a BLOCKED
    marker; the user's own SOUL.md (*user_authored*) still loads and is reported as ``flagged``."""
    if _pb._scan_for_threats(content.lstrip("\ufeff"), scope="context"):
        return "flagged" if user_authored else "blocked"
    return "truncated" if rendered_len > max_chars else "loaded"


def list_context_file_sources(
    cwd: Optional[str] = None, context_length: Optional[int] = None, allow_install_tree_fallback: bool = False,
    home_override: Path | None = None, skip_soul: bool = False,
) -> list[dict[str, Any]]:
    """One dict per context file Hermes considered, in the builder's priority order.

    Same signature semantics as ``build_context_files_prompt`` (``cwd=None`` → launch dir, install-tree guard
    unless *allow_install_tree_fallback*). Keys: ``label``, ``path``, ``chars``, ``est_tokens``, ``loaded``
    and ``status`` ∈ loaded / truncated / flagged / shadowed / blocked / empty / unreadable / skipped / suppressed.
    """
    cwd_path = _pb._context_cwd_path(cwd)
    max_chars = _pb._get_context_file_max_chars(context_length)
    suppressed = cwd_path is not None and _pb._project_context_suppressed(cwd, cwd_path, allow_install_tree_fallback)
    sources: list[dict[str, Any]] = []
    winner: Optional[str] = None
    for kind, candidate in _pb.discover_context_file_entries(cwd_path) if cwd_path is not None else ():
        label, path, content, indexed = candidate.label, candidate.path, candidate.content, candidate.indexed
        if content is None:  # refused by containment; stat would follow the link to the refused target
            content, status = "", "skipped"
        elif indexed:  # a nested document: listed by path and purpose, its body never loaded
            status = ("suppressed" if suppressed else
                      "indexed" if winner in (None, kind) else "shadowed")
            winner = None if suppressed else (winner or kind)
        else:
            # Measure the body the prompt receives: the builder drops the YAML header before injecting it,
            # so scanning or sizing the raw file would report a truncation the prompt never suffers.
            body = _pb._strip_yaml_frontmatter(content) if kind in _FRONTMATTER_STRIPPED_KINDS else content
            if not body:  # empty, unreadable, or a header with nothing under it
                status = _empty_status(path) if not content else "empty"
            elif suppressed:
                status = "suppressed"
            elif winner in (None, kind):
                winner = kind
                status = _loaded_status(body, len(f"## {label}\n\n{body}"), max_chars)
            else:
                status = "shadowed"
            content = body
        entry = _entry(label, path, content, status)
        if indexed:  # the declared header, beside the same purpose line the prompt renders
            entry["name"], entry["skills"] = candidate.name, list(candidate.skills)
        sources.append(entry)

    if not skip_soul:
        home = Path(home_override) if home_override is not None else _pb.get_hermes_home()
        soul_path = home / "SOUL.md"
        if _pb._exists_or_denied(soul_path):
            content = _pb._read_context_file(soul_path) or ""  # None only with a containment root
            status = (_loaded_status(content, len(content), max_chars, user_authored=True) if content
                      else _empty_status(soul_path))
            sources.append(_entry("SOUL.md", soul_path, content, status))
    return sources


def context_file_sources_for_agent(agent: Any) -> list[dict[str, Any]]:
    """The manifest for a live agent, resolved exactly like ``agent.system_prompt._context_files_part``
    (session cwd, install-tree policy per platform, the agent's own profile home)."""
    if getattr(agent, "skip_context_files", False):
        return []
    from agent.runtime_cwd import resolve_context_cwd
    from agent.system_prompt import _agent_home
    launch_artifact = getattr(agent, "_context_cwd_is_launch_artifact", False)
    cwd = resolve_context_cwd(include_session_override=not launch_artifact)
    ctx_len = getattr(getattr(agent, "context_compressor", None), "context_length", None)
    return list_context_file_sources(
        cwd=str(cwd) if cwd is not None else None, context_length=ctx_len if isinstance(ctx_len, int) else None,
        allow_install_tree_fallback=getattr(agent, "platform", None) in ("cli", "tui"), home_override=_agent_home(agent),
    )


def render_context_file_lines(sources: list[dict[str, Any]]) -> list[str]:
    """Plain-text ``Context files`` block for ``/context``; [] when nothing was found."""
    if not sources:
        return []
    width = max(len(str(src.get("label") or "")) for src in sources)
    lines = ["Context files"]
    for src in sources:
        glyph, note = _STATUS_DISPLAY.get(str(src.get("status") or ""), ("•", ""))
        suffix = f"  ({note})" if note else ""
        lines.append(f"{glyph} {src.get('label') or ''!s:<{width}} ~{int(src.get('est_tokens') or 0):>9,} tokens{suffix}")
    return lines
