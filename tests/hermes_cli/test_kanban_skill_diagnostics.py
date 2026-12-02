"""A force-loaded skill that does not resolve must be named, not silently skipped.

``tasks.skills`` is a list of names the worker force-loads. A name that resolves to
nothing contributes nothing to the worker's prompt, so a task that asked for two
skills can run with one and leave no trace anywhere on the board. The dispatcher now
reports the missing names at claim time as a log line plus one task event, and the
task always runs.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from hermes_cli import kanban_db as kb
from hermes_cli import kanban_db_connect as kbc
from hermes_cli import kanban_db_dispatch as kbd
from hermes_cli import kanban_skill_diagnostics as ksd


@pytest.fixture
def kanban_home(tmp_path, monkeypatch):
    """Isolated HERMES_HOME with an empty kanban DB and no bundled skills."""
    home = tmp_path / ".hermes"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    kb.init_db()
    return home


@pytest.fixture
def profile_home(tmp_path):
    """A profile home holding exactly one resolvable skill."""
    home = tmp_path / "profile"
    skill = home / "skills" / "resolvable-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: resolvable-skill\ndescription: A skill that exists.\n---\n\nBody.\n",
        encoding="utf-8",
    )
    return home


def _kinds(conn, task_id):
    return [event.kind for event in kb.list_events(conn, task_id)]


def test_unresolved_skill_is_named_in_one_event(kanban_home, profile_home):
    """The event names exactly the missing name, never the one that resolved."""
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             skills=["resolvable-skill", "no-such-skill"])
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(conn, task, profile_home=profile_home) is True
        payloads = [event.payload for event in kb.list_events(conn, tid)
                    if event.kind == ksd.SKILLS_EVENT]
    assert len(payloads) == 1
    assert payloads[0] is not None
    assert payloads[0]["skills"] == ["no-such-skill"]
    assert "resolvable-skill" not in str(payloads[0])


def test_repeated_ticks_do_not_append_the_same_finding(kanban_home, profile_home):
    """The condition outlives a tick: an unchanged finding is written once."""
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default", skills=["no-such-skill"])
        task = kb.get_task(conn, tid)
        for _ in range(3):
            ksd.diagnose_task_skills(conn, task, profile_home=profile_home)
        kinds = _kinds(conn, tid)
    assert kinds.count(ksd.SKILLS_EVENT) == 1


def test_every_skill_resolving_writes_nothing(kanban_home, profile_home):
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default", skills=["resolvable-skill"])
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(conn, task, profile_home=profile_home) is False
        kinds = _kinds(conn, tid)
    assert ksd.SKILLS_EVENT not in kinds


def test_task_without_skills_writes_nothing(kanban_home, profile_home):
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default")
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(conn, task, profile_home=profile_home) is False
        kinds = _kinds(conn, tid)
    assert ksd.SKILLS_EVENT not in kinds


def test_declared_name_and_directory_name_both_resolve(kanban_home, tmp_path):
    """A load accepts the frontmatter name or the directory name; both count."""
    home = tmp_path / "profile"
    skill = home / "skills" / "dir-name"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: declared-name\ndescription: Either alias loads it.\n---\n\nBody.\n",
        encoding="utf-8",
    )
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             skills=["declared-name", "dir-name"])
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(conn, task, profile_home=home) is False


def test_dispatch_reports_and_still_spawns(kanban_home, profile_home, monkeypatch,
                                           all_assignees_spawnable):
    """End to end: a claim with one bad name spawns anyway and leaves the event."""
    monkeypatch.setattr(ksd, "assignee_profile_home", lambda _assignee: profile_home)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             skills=["resolvable-skill", "no-such-skill"])
        res = kbd.dispatch_once(conn, dry_run=False, spawn_fn=lambda _task, _ws: 4242)
        task = kb.get_task(conn, tid)
        payloads = [event.payload for event in kb.list_events(conn, tid)
                    if event.kind == ksd.SKILLS_EVENT]
    assert [row[0] for row in res.spawned] == [tid]
    assert task is not None and task.status == "running"
    assert len(payloads) == 1
    assert payloads[0] is not None
    assert payloads[0]["skills"] == ["no-such-skill"]
    assert payloads[0]["searched"], "the event names where the dispatcher looked"
