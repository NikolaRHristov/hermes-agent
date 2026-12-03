"""Incremental worker-log reads (the live drawer appends bytes, not tails)."""

from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    path = kb.worker_log_path("t_log")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_read_from_offset_returns_only_new_bytes(log_path):
    log_path.write_text("hello\nworld\n", encoding="utf-8")

    first = kb.read_worker_log_since("t_log")
    assert first["exists"] is True
    assert first["content"] == "hello\nworld\n"
    assert first["from_offset"] == 0
    assert first["next_offset"] == 12
    assert first["reset"] is False

    with log_path.open("a", encoding="utf-8") as handle:
        handle.write("more\n")

    delta = kb.read_worker_log_since("t_log", offset=first["next_offset"])
    assert delta["content"] == "more\n"
    assert delta["from_offset"] == 12
    assert delta["next_offset"] == 17
    assert delta["reset"] is False


def test_shrunk_file_asks_the_reader_to_replace(log_path):
    log_path.write_text("fresh\n", encoding="utf-8")

    result = kb.read_worker_log_since("t_log", offset=999)

    assert result["reset"] is True
    assert result["from_offset"] == 0
    assert result["content"] == "fresh\n"


def test_tail_window_moves_and_resets(log_path):
    log_path.write_text("0123456789", encoding="utf-8")

    result = kb.read_worker_log_since("t_log", offset=0, tail_bytes=4)

    assert result["content"] == "6789"
    assert result["from_offset"] == 6
    assert result["reset"] is True


def test_missing_log_is_an_empty_non_error(log_path):
    result = kb.read_worker_log_since("t_log")

    assert result["exists"] is False
    assert result["content"] == ""
    assert result["next_offset"] == 0
