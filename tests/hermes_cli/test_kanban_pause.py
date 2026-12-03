"""Kanban-scoped pause: sentinel lifecycle and the dispatcher's gate."""

from __future__ import annotations

import pytest

from hermes_cli import kanban_pause as kp


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    return tmp_path


def test_pause_lifecycle(home):
    assert kp.is_paused() is False
    assert kp.pause_state() is None

    kp.engage("deploy freeze")

    assert kp.is_paused() is True
    state = kp.pause_state()
    assert state is not None
    assert state["reason"] == "deploy freeze"
    assert state["paused_at"]

    assert kp.disengage() is True
    assert kp.is_paused() is False
    assert kp.disengage() is False


def test_corrupt_sentinel_still_counts_as_paused(home):
    kp.sentinel_path().write_text("{not json", encoding="utf-8")

    assert kp.is_paused() is True
    # Fail safe: the file exists, so the body is reported as unknown, not lifted.
    assert kp.pause_state() == {"reason": None, "paused_at": None}


def test_dispatcher_gate_honours_the_kanban_pause(home):
    from gateway.kanban_watchers_common import _kanban_dispatch_allowed

    assert _kanban_dispatch_allowed() is True

    kp.engage("hold the queue")
    assert _kanban_dispatch_allowed() is False

    kp.disengage()
    assert _kanban_dispatch_allowed() is True


def test_dispatcher_gate_still_honours_the_global_estop(home):
    from agent import estop
    from gateway.kanban_watchers_common import _kanban_dispatch_allowed

    estop.engage("global freeze")
    try:
        assert _kanban_dispatch_allowed() is False
    finally:
        estop.disengage()

    assert _kanban_dispatch_allowed() is True
