"""Claim-time diagnostics for a task's force-loaded skills and its workspace shape.

The defects covered here are *absences*, and an absence is silent: a skill name that
does not resolve contributes nothing to the worker's prompt, so the worker runs with
fewer skills and nothing anywhere says so; a scratch workspace holds a worker's writes
in a directory that is deleted on completion. A diagnostic may never stop a task, so
each check is a log line plus one task event naming exactly what will be missing - the
same shape the dispatcher already uses for a skipped or respawn-guarded card.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, Optional, TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    import sqlite3

    from hermes_cli.kanban_db import Task

SKILLS_EVENT = "task_skills_unresolved"
SCRATCH_PATHS_EVENT = "scratch_workspace_relative_paths"

# Extensions that make a bare ``dir/file.ext`` token read as a repository path rather
# than prose, a version string or a URL fragment.
_PATH_EXTENSIONS = (
    "py", "rs", "ts", "tsx", "js", "jsx", "mjs", "cjs", "go", "rb", "java", "kt",
    "swift", "c", "h", "cc", "cpp", "hpp", "cs", "php", "ex", "exs", "lua", "sh",
    "bash", "zsh", "toml", "yaml", "yml", "json", "jsonc", "sql", "css", "scss",
    "html", "vue", "svelte", "proto", "tf", "cmake", "gradle",
)

# ``./x`` and ``../x`` are relative by construction; a bare ``src/x.py`` is relative
# because of its extension. Both refuse a match that starts inside a URL or a word.
_EXPLICIT_RELATIVE_RE = re.compile(r"(?<![\w/])(?:\./|\.\./)[\w.@%+-]+(?:/[\w.@%+-]+)*")
_EXTENDED_PATH_RE = re.compile(
    r"(?<![\w/.-])(?:[\w.@%+-]+/)+[\w.@%+-]+\.(?:" + "|".join(_PATH_EXTENSIONS) + r")\b"
)
_PATH_HINT_RE = re.compile(
    "(?:" + _EXPLICIT_RELATIVE_RE.pattern + ")|(?:" + _EXTENDED_PATH_RE.pattern + ")"
)


def _expand_entry(entry: object, home: Optional[Path]) -> Optional[Path]:
    """``~``/``${VAR}``-expanded, home-relative, resolved path for a config entry."""
    if not isinstance(entry, str) or not entry.strip():
        return None
    text = os.path.expandvars(os.path.expanduser(entry.strip()))
    if not text:
        return None
    path = Path(text)
    if not path.is_absolute() and home is not None:
        path = Path(home) / path
    try:
        return path.resolve()
    except OSError:
        return None


def _profile_skills_config(profile_home: Optional[Path]) -> dict:
    """The assignee profile's ``skills`` section, read straight from its config.yaml.

    A worker resolves skills under the assignee's home while the dispatcher runs under
    its own; reading the file keeps the two views aligned without importing the worker's
    config backend. Unreadable or malformed -> {}, so the caller falls back to the
    profile and bundled skill dirs rather than guessing.
    """
    if profile_home is None:
        return {}
    try:
        text = (Path(profile_home) / "config.yaml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    try:
        from hermes_yaml import safe_load

        data = safe_load(text)
    except Exception:
        return {}
    section = data.get("skills") if isinstance(data, dict) else None
    return section if isinstance(section, dict) else {}


def assignee_profile_home(assignee: Optional[str]) -> Optional[Path]:
    """Home directory the worker for *assignee* runs under, or the current one."""
    if assignee:
        try:
            from hermes_cli.profiles import resolve_profile_env

            return Path(resolve_profile_env(assignee))
        except Exception:
            pass
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        return None


def profile_skill_roots(profile_home: Optional[Path]) -> list[Path]:
    """Directories a worker searches for a force-loaded name, existing only.

    The profile's own skills dir, ``skills.create_dir``, ``skills.external_dirs`` and
    the bundled set - every tier below the project tier.
    """
    cfg = _profile_skills_config(profile_home)
    candidates: list[Optional[Path]] = []
    if profile_home is not None:
        candidates.append(Path(profile_home) / "skills")
        candidates.append(_expand_entry(cfg.get("create_dir"), profile_home))
        for entry in cfg.get("external_dirs") or []:
            candidates.append(_expand_entry(entry, profile_home))
    try:
        from hermes_constants import get_bundled_skills_dir

        candidates.append(get_bundled_skills_dir())
    except Exception:
        pass
    roots: list[Path] = []
    for path in candidates:
        if path is not None and path.is_dir() and path not in roots:
            roots.append(path)
    return roots


def project_skill_dirs(root: Optional[Path]) -> list[Path]:
    """Existing project-local skill dirs under *root* (``.hermes/skills``, ``.agents/skills``)."""
    if root is None:
        return []
    from agent.skill_utils import PROJECT_SKILLS_SUBDIRS

    dirs: list[Path] = []
    for sub in PROJECT_SKILLS_SUBDIRS:
        candidate = Path(root) / sub
        try:
            if candidate.is_dir():
                dirs.append(candidate)
        except OSError:
            continue
    return dirs


def trusted_project_roots(profile_home: Optional[Path]) -> set[Path]:
    """``skills.trusted_project_dirs`` as the worker's own profile reads it."""
    cfg = _profile_skills_config(profile_home)
    trusted: set[Path] = set()
    for entry in cfg.get("trusted_project_dirs") or []:
        path = _expand_entry(entry, profile_home)
        if path is not None:
            trusted.add(path)
    return trusted


def _skill_aliases(skill_md: Path, root: Path) -> set[str]:
    """The identifiers a load accepts for one skill: declared name, dir name, rel path."""
    aliases = {skill_md.parent.name}
    try:
        from agent.skill_utils import parse_frontmatter

        frontmatter, _body = parse_frontmatter(skill_md.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        frontmatter = {}
    declared = frontmatter.get("name") if isinstance(frontmatter, dict) else None
    if isinstance(declared, str) and declared.strip():
        aliases.add(declared.strip())
    try:
        aliases.add(skill_md.parent.relative_to(root).as_posix())
    except ValueError:
        pass
    return {alias for alias in aliases if alias}


def skill_names_under(roots: Iterable[Path]) -> dict[str, Path]:
    """``alias -> SKILL.md`` for every skill under *roots*."""
    from agent.skill_utils import iter_skill_index_files

    found: dict[str, Path] = {}
    for root in roots:
        try:
            for skill_md in iter_skill_index_files(root, "SKILL.md"):
                for alias in _skill_aliases(skill_md, root):
                    found.setdefault(alias, skill_md)
        except OSError:
            continue
    return found


def _last_event_payload(conn: sqlite3.Connection, task_id: str, kind: str) -> Optional[str]:
    try:
        row = conn.execute(
            "SELECT payload FROM task_events WHERE task_id = ? AND kind = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (task_id, kind),
        ).fetchone()
    except Exception:
        return None
    return None if row is None else row[0]


def _emit(conn: sqlite3.Connection, task_id: str, kind: str, payload: dict, message: str) -> bool:
    """One log line plus one task event, written only when the finding is new.

    The condition behind a check outlives a tick, so an unchanged finding must not
    append a row per tick. A diagnostic is never allowed to block the spawn loop.
    """
    from hermes_cli import kanban_db as _kb

    try:
        if _last_event_payload(conn, task_id, kind) == _kb._json_or_null(payload):
            return False
        _kb._log.warning("kanban: %s (task %s)", message, task_id)
        with _kb.write_txn(conn):
            _kb._append_event(conn, task_id, kind, payload)
        return True
    except Exception:
        return False


def unresolved_task_skills(
    skills: Iterable[str], *, profile_home: Optional[Path],
    project_root: Optional[Path] = None,
) -> tuple[list[str], list[str], dict[str, str]]:
    """``(unresolved, searched_roots, found_in_untrusted_root)`` for a task's names.

    *project_root* is the anchor a workspace without a checkout still resolves its
    project skills through. When that root is trusted, its skill dirs join the search;
    when it is not, a name found there is reported in the third element instead of
    silently counting as resolved, because the worker will not load it either.
    """
    requested = [str(name).strip() for name in skills if str(name).strip()]
    if not requested:
        return [], [], {}
    roots = profile_skill_roots(profile_home)
    searched = [str(root) for root in roots]
    resolvable = skill_names_under(roots)
    blocked: dict[str, str] = {}
    if project_root is not None:
        try:
            anchor = Path(project_root).resolve()
        except OSError:
            anchor = None
        if anchor is not None:
            dirs = project_skill_dirs(anchor)
            if anchor in trusted_project_roots(profile_home):
                resolvable.update(skill_names_under(dirs))
                searched.extend(str(path) for path in dirs)
            else:
                untrusted = skill_names_under(dirs)
                blocked = {
                    name: str(anchor) for name in requested
                    if name in untrusted and name not in resolvable
                }
    missing = [name for name in requested if name not in resolvable and name not in blocked]
    return missing, searched, blocked


def diagnose_task_skills(
    conn: sqlite3.Connection, task: Task, *, profile_home: Optional[Path] = None,
    project_root: Optional[Path] = None,
) -> bool:
    """Report requested skill names that no skill root can serve.

    Names are reported, never dropped: the task still runs with whatever did resolve.
    """
    if profile_home is None:
        profile_home = assignee_profile_home(task.assignee)
    if project_root is None:
        from agent.skill_utils import project_root_anchor

        project_root = project_root_anchor()
    missing, searched, blocked = unresolved_task_skills(
        task.skills or [], profile_home=profile_home, project_root=project_root,
    )
    if not missing and not blocked:
        return False
    details = []
    if missing:
        details.append("will not load: " + ", ".join(missing))
    for name, root in sorted(blocked.items()):
        details.append(
            f"{name} exists under {root}, which is not in skills.trusted_project_dirs, "
            "so it will not load"
        )
    message = "force-loaded skills missing from the worker: " + "; ".join(details)
    payload = {"skills": missing, "assignee": task.assignee, "searched": searched}
    if blocked:
        payload["skills_found_untrusted"] = sorted(blocked)
        payload["untrusted_project_roots"] = sorted(set(blocked.values()))
    return _emit(conn, task.id, SKILLS_EVENT, payload, message)


def repo_relative_path_hits(body: Optional[str], *, limit: int = 4) -> list[str]:
    """Repo-relative path tokens in *body* (``./x``, ``../x``, ``src/y.py``), deduped."""
    hits: list[str] = []
    for match in _PATH_HINT_RE.finditer(body or ""):
        token = match.group(0).rstrip(".,;:)")
        if token and token not in hits:
            hits.append(token)
        if len(hits) >= limit:
            break
    return hits


def diagnose_scratch_workspace(
    conn: sqlite3.Connection, task: Task, *, workspace: Optional[str] = None,
) -> bool:
    """Report a scratch workspace that a repo-relative task body will not survive.

    A worker trusts its cwd. When the body talks about repository paths and the
    workspace is an empty temporary directory, the work lands where it is deleted on
    completion. Diagnostic only: the workspace kind is never changed here, and the task
    is never blocked.
    """
    if (task.workspace_kind or "scratch") != "scratch" or not workspace:
        return False
    path = Path(workspace)
    try:
        if (path / ".git").exists():
            return False
    except OSError:
        return False
    hits = repo_relative_path_hits(task.body)
    if not hits:
        return False
    message = (
        f"the body references repo-relative paths ({', '.join(hits)}) but the scratch "
        f"workspace {path} is not a repository, so writes land in a temporary directory "
        "that is deleted when the task completes. Use a `dir` workspace to keep them"
    )
    return _emit(
        conn, task.id, SCRATCH_PATHS_EVENT,
        {"paths": hits, "workspace": str(path)},
        message,
    )


def diagnose_claim(
    conn: sqlite3.Connection, task: Task, *, workspace: Optional[str] = None,
    profile_home: Optional[Path] = None,
) -> None:
    """Run every claim-time diagnostic. Each is independent, best-effort and non-fatal."""
    for check in (
        lambda: diagnose_task_skills(conn, task, profile_home=profile_home),
        lambda: diagnose_scratch_workspace(conn, task, workspace=workspace),
    ):
        try:
            check()
        except Exception:
            # A diagnostic never blocks a spawn.
            continue
