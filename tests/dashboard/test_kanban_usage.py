"""Worker-session telemetry: usage counters, live activity, admission join."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc

_MODULE_PATH = Path(__file__).resolve().parents[2] / "plugins" / "kanban" / "dashboard" / "kanban_usage.py"
_spec = importlib.util.spec_from_file_location("kanban_usage_under_test", _MODULE_PATH)
assert _spec is not None and _spec.loader is not None
ku = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ku)

SESSION_SCHEMA = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, user_id TEXT, model TEXT, model_config TEXT,
    system_prompt TEXT, parent_session_id TEXT, started_at REAL NOT NULL, ended_at REAL,
    end_reason TEXT, message_count INTEGER DEFAULT 0, tool_call_count INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0, cache_write_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0, cwd TEXT, billing_provider TEXT, billing_base_url TEXT,
    billing_mode TEXT, estimated_cost_usd REAL, actual_cost_usd REAL, cost_status TEXT,
    cost_source TEXT, pricing_version TEXT, title TEXT, api_call_count INTEGER DEFAULT 0,
    last_activity_at REAL, profile_name TEXT
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, role TEXT NOT NULL,
    content TEXT, tool_call_id TEXT, tool_calls TEXT, tool_name TEXT, timestamp REAL NOT NULL,
    token_count INTEGER, active INTEGER NOT NULL DEFAULT 1
);
"""


def _state_db(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(SESSION_SCHEMA)
    return conn


def _seed_session(conn: sqlite3.Connection, session_id: str = "s1", *, ended: bool = False) -> None:
    conn.execute(
        "INSERT INTO sessions (id, source, model, profile_name, started_at, ended_at, last_activity_at,"
        " message_count, tool_call_count, api_call_count, input_tokens, output_tokens,"
        " cache_read_tokens, cache_write_tokens, reasoning_tokens, estimated_cost_usd)"
        " VALUES (?, 'kanban', 'model-x', 'default', 100.0, ?, 160.0, 9, 4, 3, 1200, 300, 8000, 0, 0, 0.25)",
        (session_id, 200.0 if ended else None),
    )
    rows = [
        ("assistant", None, "Working on the card.\nSecond line.", None, None),
        ("tool", "terminal", json.dumps({"output": "x" * 900}), None, 120.0),
        ("tool", "terminal", json.dumps({"command": "git status --short"}), None, 121.0),
        ("tool", "file", json.dumps({"path": "/tmp/a.ts", "ok": True}), None, 122.0),
        ("assistant", None, "", json.dumps([{"function": {"name": "terminal"}}]), 123.0),
    ]
    for role, tool_name, content, tool_calls, ts in rows:
        conn.execute(
            "INSERT INTO messages (session_id, role, content, tool_name, tool_calls, timestamp)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, role, content, tool_name, tool_calls, ts or 124.0),
        )
    conn.commit()


def test_session_usage_counts_and_tool_breakdown(tmp_path):
    db = tmp_path / "state.db"
    conn = _state_db(db)
    _seed_session(conn)
    conn.close()

    usage = ku.session_usage("s1", db_path=str(db))

    assert usage is not None
    assert usage["running"] is True
    assert usage["model"] == "model-x"
    assert usage["total_tokens"] == 1500
    assert usage["cache_read_tokens"] == 8000
    assert usage["tool_call_count"] == 4
    assert usage["api_call_count"] == 3
    assert usage["estimated_cost_usd"] == pytest.approx(0.25)
    assert usage["tools"][0] == {"name": "terminal", "count": 2}
    assert {row["name"] for row in usage["tools"]} == {"terminal", "file"}


def test_session_usage_missing_store_is_none(tmp_path):
    assert ku.session_usage("s1", db_path=str(tmp_path / "absent.db")) is None


def test_session_activity_is_a_cursor_poll(tmp_path):
    db = tmp_path / "state.db"
    conn = _state_db(db)
    _seed_session(conn)
    conn.close()

    first = ku.session_activity("s1", after_id=0, limit=2, db_path=str(db))
    assert [m["role"] for m in first["messages"]] == ["assistant", "tool"]
    assert first["more"] is True
    assert first["cursor"] == first["messages"][-1]["id"]
    # A tool preview is the useful argument, not the raw JSON blob.
    assert first["messages"][1]["preview"].startswith("x")

    rest = ku.session_activity("s1", after_id=first["cursor"], limit=10, db_path=str(db))
    assert rest["more"] is False
    assert [m["tool_name"] for m in rest["messages"]] == ["terminal", "file", None]
    assert rest["messages"][0]["preview"] == "git status --short"
    assert rest["messages"][1]["preview"] == "/tmp/a.ts"
    assert rest["messages"][2]["tool_calls"] == ["terminal"]

    empty = ku.session_activity("s1", after_id=rest["cursor"], limit=10, db_path=str(db))
    assert empty["messages"] == []
    assert empty["cursor"] == rest["cursor"]


def _running_task(conn: sqlite3.Connection, *, session_id: str, db_path: str) -> kb.Task:
    task_id = kb.create_task(conn, title="Telemetry card", assignee="default")
    conn.execute(
        "INSERT INTO task_runs (id, task_id, profile, status, started_at, worker_pid)"
        " VALUES (7, ?, 'default', 'running', 100, 4242)", (task_id,))
    conn.execute(
        "UPDATE tasks SET status='running', current_run_id=7, worker_pid=4242 WHERE id=?", (task_id,))
    kb._append_event(
        conn, task_id, "owner_admitted",
        {"db": db_path, "session_id": session_id, "request_id": "kanban:test", "pid": 4242},
        run_id=7)
    conn.commit()
    task = kb.get_task(conn, task_id)
    assert task is not None
    return task


def test_task_usage_joins_the_admission_event(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()

    db = tmp_path / "state.db"
    state = _state_db(db)
    _seed_session(state)
    state.close()

    conn = kbc.connect()
    try:
        task = _running_task(conn, session_id="s1", db_path=str(db))
        usage = ku.task_usage(conn, task)
        live = ku.running_usage(conn, task)
    finally:
        conn.close()

    assert usage["running"] is True
    assert usage["session"]["session_id"] == "s1"
    assert usage["runs"][0]["run_id"] == 7
    assert usage["runs"][0]["usage"]["total_tokens"] == 1500
    assert usage["totals"]["sessions"] == 1
    assert usage["totals"]["input_tokens"] == 1200
    assert usage["totals"]["estimated_cost_usd"] == pytest.approx(0.25)

    # The board chip is the compact slice.
    assert live["total_tokens"] == 1500
    assert "tools" not in live


def test_task_activity_uses_the_latest_admission(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()

    db = tmp_path / "state.db"
    state = _state_db(db)
    _seed_session(state)
    state.close()

    conn = kbc.connect()
    try:
        task = _running_task(conn, session_id="s1", db_path=str(db))
        activity = ku.task_activity(conn, task, after_id=0, limit=3)
    finally:
        conn.close()

    assert activity["session_id"] == "s1"
    assert len(activity["messages"]) == 3
    assert activity["more"] is True
