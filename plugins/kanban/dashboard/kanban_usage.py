"""Worker-session telemetry for the kanban dashboard.

``task_runs`` says WHEN a worker ran; the session store says WHAT it spent. This
module joins the two. A run's worker session is named by the ``owner_admitted``
event its gateway owner writes (``{"db": ..., "session_id": ...}``), so the join
needs no new schema: read the event, then read that profile's ``state.db``
read-only for token counters, tool-call counts and the live message stream.

Everything is best-effort by design: an older board, a profile that has been
deleted, or a ``state.db`` that is momentarily locked yields ``None``/empty
rather than an exception. A card must keep rendering when its telemetry cannot
be read - the numbers are an enrichment, not the board's truth.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from hermes_cli import kanban_db

# One activity preview line stays readable in the drawer's narrow feed.
_PREVIEW_CHARS = 280
# A live poll asks for what is new; the first load may ask for more history.
_ACTIVITY_DEFAULT_LIMIT = 200
_ACTIVITY_MAX_LIMIT = 1000

_TOKEN_COLUMNS = (
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens",
)


def _ro_connect(db_path: str | Path) -> Optional[sqlite3.Connection]:
    """Read-only connection to a session store; ``None`` when it is not there.

    WAL readers never block the writer, and a short busy timeout keeps a poll
    from stalling the dashboard on a checkpoint.
    """
    path = Path(db_path)
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (table,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None


# --- session resolution ------------------------------------------------------

def session_ref(conn: sqlite3.Connection, task_id: str, run_id: Optional[int] = None) -> Optional[dict]:
    """``{session_id, db, pid}`` for a run's worker session, or ``None``.

    The gateway's owner writes ``owner_admitted`` when it adopts a claim; its
    payload is the only durable link between a card and the session that worked
    it. ``run_id=None`` means "the latest admission on this card".
    """
    if run_id is None:
        row = conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND kind='owner_admitted' ORDER BY id DESC LIMIT 1",
            (task_id,)).fetchone()
    else:
        row = conn.execute(
            "SELECT payload FROM task_events WHERE task_id=? AND run_id=? AND kind='owner_admitted' "
            "ORDER BY id DESC LIMIT 1",
            (task_id, run_id)).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"] or "{}")
    except (TypeError, ValueError):
        return None
    session_id = payload.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    return {
        "session_id": session_id,
        "db": payload.get("db") if isinstance(payload.get("db"), str) else None,
        "pid": payload.get("pid"),
    }


def _profile_db(profile: Optional[str]) -> Optional[str]:
    """Fallback ``state.db`` for a profile whose admission payload carried none."""
    try:
        from hermes_cli.kanban_skill_diagnostics import assignee_profile_home

        home = assignee_profile_home(profile)
    except Exception:
        home = None
    if home is None:
        return None
    return str(Path(home) / "state.db")


# --- usage -------------------------------------------------------------------

def _session_row(conn: sqlite3.Connection, session_id: str) -> Optional[sqlite3.Row]:
    if not _has_table(conn, "sessions"):
        return None
    try:
        return conn.execute("SELECT * FROM sessions WHERE id=? LIMIT 1", (session_id,)).fetchone()
    except sqlite3.Error:
        return None


def _tool_breakdown(conn: sqlite3.Connection, session_id: str) -> list[dict]:
    if not _has_table(conn, "messages"):
        return []
    try:
        rows = conn.execute(
            "SELECT tool_name AS name, COUNT(*) AS n FROM messages "
            "WHERE session_id=? AND role='tool' AND tool_name IS NOT NULL AND tool_name != '' "
            "GROUP BY tool_name ORDER BY n DESC, name ASC",
            (session_id,)).fetchall()
    except sqlite3.Error:
        return []
    return [{"name": row["name"], "count": int(row["n"])} for row in rows]


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def session_usage(
    session_id: str,
    *,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
    tools: bool = True,
) -> Optional[dict]:
    """Token + call counters for one worker session; ``None`` when unreadable."""
    db_path = db_path or _profile_db(profile)
    if not db_path:
        return None
    conn = _ro_connect(db_path)
    if conn is None:
        return None
    try:
        row = _session_row(conn, session_id)
        if row is None:
            return None
        row = dict(row)
        input_tokens = _int(row.get("input_tokens"))
        output_tokens = _int(row.get("output_tokens"))
        usage = {
            "found": True,
            "session_id": session_id,
            "profile": row.get("profile_name") or profile,
            "model": row.get("model"),
            "source": row.get("source"),
            "running": row.get("ended_at") is None,
            "started_at": row.get("started_at"),
            "ended_at": row.get("ended_at"),
            "last_activity_at": row.get("last_activity_at"),
            "message_count": _int(row.get("message_count")),
            "tool_call_count": _int(row.get("tool_call_count")),
            "api_call_count": _int(row.get("api_call_count")),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": _int(row.get("cache_read_tokens")),
            "cache_write_tokens": _int(row.get("cache_write_tokens")),
            "reasoning_tokens": _int(row.get("reasoning_tokens")),
            # What the provider billed as tokens in + out; cache reads are
            # reported separately because providers price them differently.
            "total_tokens": input_tokens + output_tokens,
            "estimated_cost_usd": row.get("estimated_cost_usd"),
            "actual_cost_usd": row.get("actual_cost_usd"),
            "cost_status": row.get("cost_status"),
            "tools": _tool_breakdown(conn, session_id) if tools else [],
        }
        return usage
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def compact_usage(usage: Optional[dict]) -> Optional[dict]:
    """The card-badge slice: enough for a live chip, small enough for /board."""
    if not usage:
        return None
    return {
        "session_id": usage["session_id"],
        "model": usage.get("model"),
        "running": usage.get("running"),
        "total_tokens": usage.get("total_tokens", 0),
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "cache_read_tokens": usage.get("cache_read_tokens", 0),
        "tool_call_count": usage.get("tool_call_count", 0),
        "api_call_count": usage.get("api_call_count", 0),
        "estimated_cost_usd": usage.get("estimated_cost_usd"),
    }


def run_usage(conn: sqlite3.Connection, task_id: str, run, *, tools: bool = True) -> Optional[dict]:
    """Session usage for one ``task_runs`` row, joined through its admission."""
    ref = session_ref(conn, task_id, run.id)
    if ref is None:
        return None
    return session_usage(ref["session_id"], db_path=ref.get("db"), profile=run.profile, tools=tools)


def task_usage(conn: sqlite3.Connection, task) -> dict:
    """Every run's usage plus the live session and summed totals."""
    runs = kanban_db.list_runs(conn, task.id)
    runs_out: list[dict] = []
    totals = {
        "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
        "tool_call_count": 0, "api_call_count": 0, "message_count": 0,
        "estimated_cost_usd": None, "sessions": 0,
    }
    live: Optional[dict] = None
    for run in runs:
        # The per-tool histogram is only worth scanning for the newest attempt;
        # older runs contribute counters, not tool names.
        usage = run_usage(conn, task.id, run, tools=run.id == task.current_run_id)
        runs_out.append({
            "run_id": run.id,
            "profile": run.profile,
            "status": run.status,
            "outcome": run.outcome,
            "started_at": run.started_at,
            "ended_at": run.ended_at,
            "session_id": usage["session_id"] if usage else None,
            "usage": usage,
        })
        if usage is None:
            continue
        totals["sessions"] += 1
        for key in ("input_tokens", "output_tokens", "cache_read_tokens",
                    "tool_call_count", "api_call_count", "message_count"):
            totals[key] += _int(usage.get(key))
        cost = usage.get("estimated_cost_usd")
        if isinstance(cost, (int, float)):
            totals["estimated_cost_usd"] = float(totals["estimated_cost_usd"] or 0) + float(cost)
        if run.id == task.current_run_id and usage.get("running"):
            live = usage
    if live is None and task.status == "running" and runs_out:
        # A just-closed session can still be the card's freshest number.
        candidate = runs_out[0]
        live = candidate["usage"] if candidate.get("usage") and candidate["usage"].get("running") else None
    return {
        "task_id": task.id,
        "running": task.status == "running",
        "session": live,
        "runs": runs_out,
        "totals": totals,
    }


def running_usage(conn: sqlite3.Connection, task) -> Optional[dict]:
    """Compact usage for a running card's live chip (``/board`` enrichment)."""
    if task.status != "running" or task.current_run_id is None:
        return None
    ref = session_ref(conn, task.id, task.current_run_id)
    if ref is None:
        return None
    profile = None
    try:
        run = conn.execute("SELECT profile FROM task_runs WHERE id=?", (task.current_run_id,)).fetchone()
        profile = run["profile"] if run is not None else None
    except sqlite3.Error:
        profile = None
    return compact_usage(session_usage(ref["session_id"], db_path=ref.get("db"), profile=profile, tools=False))


# --- live activity -----------------------------------------------------------

def _parse_tool_calls(raw: Any) -> list[str]:
    """Tool names out of a message's ``tool_calls`` JSON (OpenAI or list shape)."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    names: list[str] = []
    if isinstance(parsed, list):
        for call in parsed:
            if not isinstance(call, dict):
                continue
            fn = call.get("function") if isinstance(call.get("function"), dict) else call
            name = fn.get("name") if isinstance(fn, dict) else None
            if isinstance(name, str) and name:
                names.append(name)
    return names


def _one_line(text: str, limit: int = _PREVIEW_CHARS) -> str:
    line = " ".join(str(text).split())
    return line if len(line) <= limit else line[: limit - 1] + "..."


def _tool_preview(content: Any) -> str:
    """The useful line out of a tool result's JSON, not the JSON itself."""
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except (TypeError, ValueError):
            return _one_line(content)
    else:
        parsed = content
    if isinstance(parsed, dict):
        for key in ("command", "path", "file_path", "query", "url", "pattern", "title", "message"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return _one_line(value)
        if parsed.get("ok") is False:
            for key in ("error", "detail", "reason"):
                value = parsed.get(key)
                if isinstance(value, str) and value.strip():
                    return _one_line(value)
        for value in parsed.values():
            if isinstance(value, str) and value.strip():
                return _one_line(value)
    return _one_line(content)


def _activity_preview(role: str, tool_name: Optional[str], content: Any, tool_calls: list[str]) -> str:
    if role == "tool":
        return _tool_preview(content)
    if role == "assistant":
        text = content if isinstance(content, str) else ""
        if text.strip():
            return _one_line(text)
        if tool_calls:
            return "→ " + ", ".join(tool_calls)
        return ""
    return _one_line(content or "")


def session_activity(
    session_id: str,
    *,
    after_id: int = 0,
    limit: int = _ACTIVITY_DEFAULT_LIMIT,
    db_path: Optional[str] = None,
    profile: Optional[str] = None,
) -> dict:
    """Messages after ``after_id`` from a worker session, oldest first.

    ``cursor`` is the last id in this page (or ``after_id`` when empty), so a
    poller appends without re-reading what it already has.
    """
    limit = max(1, min(int(limit or _ACTIVITY_DEFAULT_LIMIT), _ACTIVITY_MAX_LIMIT))
    out: dict = {"session_id": session_id, "cursor": after_id, "messages": [], "more": False}
    db_path = db_path or _profile_db(profile)
    if not db_path:
        return out
    conn = _ro_connect(db_path)
    if conn is None:
        return out
    try:
        if not _has_table(conn, "messages"):
            return out
        columns = _columns(conn, "messages")
        active = " AND active=1" if "active" in columns else ""
        try:
            if int(after_id or 0) <= 0:
                # A fresh feed wants the newest page (a long run's beginning is
                # archaeology, not live context); the client then polls forward.
                rows = conn.execute(
                    "SELECT id, role, tool_name, content, tool_calls, token_count, timestamp FROM messages "
                    f"WHERE session_id=?{active} ORDER BY id DESC LIMIT ?",
                    (session_id, limit)).fetchall()[::-1]
                more = len(rows) >= limit
            else:
                rows = conn.execute(
                    "SELECT id, role, tool_name, content, tool_calls, token_count, timestamp FROM messages "
                    f"WHERE session_id=? AND id > ?{active} ORDER BY id ASC LIMIT ?",
                    (session_id, int(after_id), limit + 1)).fetchall()
                more = len(rows) > limit
                rows = rows[:limit]
        except sqlite3.Error:
            return out
        messages = []
        for row in rows:
            tool_calls = _parse_tool_calls(row["tool_calls"])
            messages.append({
                "id": int(row["id"]),
                "role": row["role"],
                "tool_name": row["tool_name"],
                "preview": _activity_preview(row["role"], row["tool_name"], row["content"], tool_calls),
                "tool_calls": tool_calls,
                "token_count": _int(row["token_count"]) or None,
                "timestamp": row["timestamp"],
            })
        out["messages"] = messages
        out["cursor"] = messages[-1]["id"] if messages else int(after_id or 0)
        out["more"] = more
        return out
    finally:
        conn.close()


def task_activity(conn: sqlite3.Connection, task, *, after_id: int = 0, limit: int = _ACTIVITY_DEFAULT_LIMIT) -> dict:
    """Activity for the card's current (else latest) worker session."""
    run_id = task.current_run_id
    ref = session_ref(conn, task.id, run_id) if run_id is not None else None
    if ref is None:
        ref = session_ref(conn, task.id)
    if ref is None:
        return {"session_id": None, "cursor": after_id, "messages": [], "more": False}
    return session_activity(
        ref["session_id"], after_id=after_id, limit=limit, db_path=ref.get("db"))
