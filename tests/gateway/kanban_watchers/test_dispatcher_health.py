"""The gateway's 'dispatcher stuck' warning must be cap-aware.

A board configured with ``kanban.max_in_progress_per_profile: 1`` is serial by
design: while one worker runs, every tick legitimately spawns nothing even
though the ready queue is non-empty. That is not a stall, and warning about it
every 60 seconds trains operators to ignore the warning. A ready queue that
sits below the cap and still spawns nothing (for example a spawn refused with
"Kanban execution unknown; retained by owner") is a genuine stall and must
keep warning.
"""
from __future__ import annotations

import asyncio
import logging

import pytest

# Imported at collection time: the gateway package pulls in the CLI bootstrap,
# which reads the process Hermes home; doing it inside a test trips the
# tests/home_io_guard tripwire.
from gateway.run import GatewayRunner

STUCK_WARNING = "kanban dispatcher stuck"
TICKS = 8
# Three offloaded calls per tick: zombie reaper, tick_once, stall_probe.
TO_THREAD_CALLS_PER_TICK = 3


@pytest.fixture()
def board_home(monkeypatch, tmp_path):
    """A throwaway Hermes home with one real profile (``alpha``) and a board DB."""
    home = tmp_path / "home"
    (home / "profiles" / "alpha").mkdir(parents=True)
    (home / "profiles" / "alpha" / "config.yaml").write_text("{}\n", encoding="utf-8")
    (home / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(home))
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.delenv("HERMES_KANBAN_DISPATCH_IN_GATEWAY", raising=False)
    from hermes_cli import kanban_db as kb

    kb.init_db()
    return kb


def _seed(kb, *, running: bool, ready: int = 3) -> None:
    """One optional running card plus *ready* queued cards, all for ``alpha``."""
    from hermes_cli import kanban_db_connect as kbc

    with kbc.connect_closing() as conn:
        kb.create_board(slug="default", name="Test")
        busy = kb.create_task(conn, title="busy", assignee="alpha")
        for i in range(ready):
            kb.create_task(conn, title=f"queued{i}", assignee="alpha")
    if running:
        with kbc.connect_closing() as conn:
            assert kb.claim_task(conn, busy) is not None


def _run_watcher(monkeypatch, caplog, *, kanban_cfg: dict, spawn):
    """Drive ``_kanban_dispatcher_watcher`` for TICKS ticks; return gateway.run records."""
    import hermes_cli.config as config_mod
    from hermes_cli import kanban_db_dispatch as kbd

    runner = object.__new__(GatewayRunner)
    runner._running = True
    monkeypatch.setattr(config_mod, "load_config", lambda: {"kanban": kanban_cfg})
    # dispatch_once falls back to _default_spawn; a fake keeps the host out of it.
    monkeypatch.setattr(kbd, "_default_spawn", spawn)

    calls = {"n": 0}

    async def _to_thread(fn, *args, **kwargs):
        calls["n"] += 1
        result = fn(*args, **kwargs)
        if calls["n"] >= TO_THREAD_CALLS_PER_TICK * TICKS:
            runner._running = False
        return result

    async def _sleep(_delay):
        return None

    monkeypatch.setattr(asyncio, "to_thread", _to_thread)
    monkeypatch.setattr(asyncio, "sleep", _sleep)
    with caplog.at_level(logging.DEBUG, logger="gateway.run"):
        asyncio.run(asyncio.wait_for(runner._kanban_dispatcher_watcher(), timeout=30.0))
    return [rec for rec in caplog.records if rec.name == "gateway.run"]


def test_saturated_per_profile_cap_is_not_reported_as_a_stall(board_home, monkeypatch, caplog):
    """cap=1 with one worker running: the ready backlog is correctly idle."""
    _seed(board_home, running=True, ready=3)
    records = _run_watcher(
        monkeypatch,
        caplog,
        kanban_cfg={
            "dispatch_in_gateway": True,
            "dispatch_interval_seconds": 1,
            "max_in_progress_per_profile": 1,
            "auto_decompose": False,
        },
        spawn=lambda *args, **kwargs: 4242,
    )
    stuck = [
        rec for rec in records
        if rec.levelno >= logging.WARNING and STUCK_WARNING in rec.getMessage()
    ]
    assert not stuck, [rec.getMessage() for rec in stuck]
    # The reason is still recorded, at debug level only.
    quiet_reason = [
        rec for rec in records
        if rec.levelno == logging.DEBUG and "saturated concurrency cap" in rec.getMessage()
    ]
    assert quiet_reason, [rec.getMessage() for rec in records if rec.levelno == logging.DEBUG]


def test_ready_queue_below_the_cap_still_warns(board_home, monkeypatch, caplog):
    """No running worker and a spawn the host refuses: a real stall, still shouted about."""
    _seed(board_home, running=False, ready=2)

    def _refuse(*args, **kwargs):
        raise RuntimeError("Kanban execution unknown; retained by owner")

    records = _run_watcher(
        monkeypatch,
        caplog,
        kanban_cfg={
            "dispatch_in_gateway": True,
            "dispatch_interval_seconds": 1,
            "max_in_progress_per_profile": 1,
            # Keep the cards retryable so the queue stays populated while the
            # warning window fills; the breaker is not what this test pins.
            "failure_limit": 99,
            "auto_decompose": False,
        },
        spawn=_refuse,
    )
    stuck = [
        rec for rec in records
        if rec.levelno >= logging.WARNING and STUCK_WARNING in rec.getMessage()
    ]
    assert stuck, [rec.getMessage() for rec in records]
    assert "consecutive ticks" in stuck[0].getMessage()
