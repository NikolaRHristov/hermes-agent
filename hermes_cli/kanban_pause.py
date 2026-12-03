"""Kanban dispatch pause - a resumable stop for NEW kanban work only.

The global emergency stop (``hermes pause``) halts cron, gateway turns and the
kanban dispatcher together. This sentinel is the kanban-scoped counterpart: it
stops the dispatcher (spawning and auto-decompose) on its next tick while
running workers finish naturally, and it leaves cron and chat turns alone.

The marker is ``$HERMES_HOME/KANBAN_PAUSE``. Like the ESTOP sentinel it is
profile-aware (the fleet root is honoured when it differs), the body is optional
JSON ``{"reason", "paused_at"}``, and a corrupt/empty file still counts as
paused (fail safe). A stat error also reports paused: refusing new work is the
safe direction for a stop control.
"""

from __future__ import annotations

import json
import threading
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

from agent.file_safety import _hermes_home_path as _hermes_home
from agent.file_safety import _hermes_root_path as _canonical_root

SENTINEL_NAME = "KANBAN_PAUSE"

# Log-once-per-engagement guard for the dispatcher's gate (one line per pause,
# not one per tick).
_log_lock = threading.Lock()
_logged = False


def sentinel_path() -> Path:
    """Path of the sentinel this process writes on pause."""
    return _hermes_home() / SENTINEL_NAME


def _candidate_sentinel_paths() -> list[Path]:
    """Profile home first, then the fleet root when it is a different directory."""
    primary = sentinel_path()
    try:
        root = _canonical_root() / SENTINEL_NAME
    except Exception:
        return [primary]
    try:
        distinct = root.resolve() != primary.resolve()
    except Exception:
        distinct = root != primary
    return [primary, root] if distinct else [primary]


def is_paused() -> bool:
    """True while a pause sentinel exists; fail SAFE (True) on stat errors."""
    saw_stat_error = False
    for path in _candidate_sentinel_paths():
        try:
            if path.exists():
                return True
        except OSError:
            saw_stat_error = True
    return saw_stat_error


def engage(reason: Optional[str] = None) -> Path:
    """Create the pause sentinel. Idempotent; re-pausing refreshes the body."""
    path = sentinel_path()
    payload = {"paused_at": datetime.now(UTC).isoformat(), "reason": reason or None}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError:
        with suppress(OSError):
            path.touch(exist_ok=True)
    global _logged
    with _log_lock:
        _logged = False
    return path


def disengage() -> bool:
    """Remove every visible sentinel; True when at least one was removed."""
    lifted = False
    for path in _candidate_sentinel_paths():
        try:
            path.unlink()
            lifted = True
        except (OSError, AttributeError):
            continue
    global _logged
    with _log_lock:
        _logged = False
    return lifted


def pause_state() -> Optional[dict]:
    """``{"reason", "paused_at"}`` while paused, else None.

    An unreadable/corrupt body still reports paused with both fields None.
    """
    if not is_paused():
        return None
    state = {"reason": None, "paused_at": None}
    found = False
    for path in _candidate_sentinel_paths():
        try:
            if not path.exists():
                continue
        except OSError:
            return state
        except AttributeError:
            continue
        found = True
        with suppress(OSError, ValueError, AttributeError):
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                state = {
                    "reason": raw.get("reason") or None,
                    "paused_at": raw.get("paused_at") or None,
                }
                break
    return state if found else None


def log_once(logger) -> None:
    """Log the engaged state once per engagement (the dispatcher calls per tick)."""
    global _logged
    with _log_lock:
        if _logged:
            return
        _logged = True
    state = pause_state() or {}
    reason = f" ({state['reason']})" if state.get("reason") else ""
    logger.info("kanban dispatch paused%s; running workers finish, resume to continue", reason)
