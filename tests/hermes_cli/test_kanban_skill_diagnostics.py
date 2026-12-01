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


def _project_with_skill(root: Path, name: str) -> Path:
    skill = root / ".hermes" / "skills" / name
    skill.mkdir(parents=True)
    (root / ".git").mkdir(exist_ok=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: from the project\n---\n\nBody.\n",
        encoding="utf-8",
    )
    return root


def test_skill_in_a_trusted_project_root_resolves(kanban_home, tmp_path):
    """The anchor joins the search, so a project skill on the anchored root is fine."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _project_with_skill(tmp_path / "proj", "project-skill")
    (profile / "config.yaml").write_text(
        f"skills:\n  trusted_project_dirs: ['{repo}']\n", encoding="utf-8"
    )
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default", skills=["project-skill"])
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(
            conn, task, profile_home=profile, project_root=repo) is False
        kinds = _kinds(conn, tid)
    assert ksd.SKILLS_EVENT not in kinds


def test_skill_in_an_untrusted_project_root_is_named_with_the_reason(kanban_home, tmp_path):
    """Found but unusable is a different finding from missing, and says so."""
    profile = tmp_path / "profile"
    profile.mkdir()
    repo = _project_with_skill(tmp_path / "proj", "project-skill")
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             skills=["project-skill", "nowhere-skill"])
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_task_skills(
            conn, task, profile_home=profile, project_root=repo) is True
        payloads = [event.payload for event in kb.list_events(conn, tid)
                    if event.kind == ksd.SKILLS_EVENT]
    assert len(payloads) == 1
    assert payloads[0] is not None
    assert payloads[0]["skills"] == ["nowhere-skill"]
    assert payloads[0]["skills_found_untrusted"] == ["project-skill"]
    assert payloads[0]["untrusted_project_roots"] == [str(repo.resolve())]


def test_project_root_env_is_empty_without_config(kanban_home):
    from agent import skill_utils

    skill_utils._external_dirs_cache_clear()
    assert kbd.project_root_env() == {}


def test_project_root_env_exports_the_configured_root(kanban_home, tmp_path):
    from agent import skill_utils

    repo = tmp_path / "proj"
    repo.mkdir()
    (kanban_home / "config.yaml").write_text(
        f"kanban:\n  project_root: '{repo}'\n", encoding="utf-8"
    )
    skill_utils._external_dirs_cache_clear()
    assert kbd.project_root_env() == {skill_utils.KANBAN_PROJECT_ROOT_ENV: str(repo.resolve())}


def test_repo_relative_path_hits_reads_paths_not_prose():
    body = (
        "Edit `src/app.py` and ./scripts/build.sh, then check ../lib/core.rs. "
        "See https://example.com/docs/guide.md for context; the 2/3 split is fine."
    )
    hits = ksd.repo_relative_path_hits(body)
    assert "src/app.py" in hits
    assert "./scripts/build.sh" in hits
    assert "../lib/core.rs" in hits
    assert not any("example.com" in hit for hit in hits), hits
    assert "2/3" not in hits


def test_scratch_workspace_with_repo_paths_is_reported(kanban_home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Change src/app.py and run ./scripts/test.sh",
                             workspace_kind="scratch")
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_scratch_workspace(conn, task, workspace=str(workspace)) is True
        payloads = [event.payload for event in kb.list_events(conn, tid)
                    if event.kind == ksd.SCRATCH_PATHS_EVENT]
    assert len(payloads) == 1
    assert payloads[0] is not None
    assert payloads[0]["paths"] == ["src/app.py", "./scripts/test.sh"]
    assert payloads[0]["workspace"] == str(workspace)


def test_workspace_that_is_a_repository_is_not_reported(kanban_home, tmp_path):
    workspace = tmp_path / "ws"
    (workspace / ".git").mkdir(parents=True)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Change src/app.py", workspace_kind="scratch")
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_scratch_workspace(conn, task, workspace=str(workspace)) is False
        kinds = _kinds(conn, tid)
    assert ksd.SCRATCH_PATHS_EVENT not in kinds


@pytest.mark.parametrize("kind", ["dir", "worktree"])
def test_preserved_workspace_kinds_are_not_reported(kanban_home, tmp_path, kind):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Change src/app.py", workspace_kind=kind,
                             workspace_path=str(workspace))
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_scratch_workspace(conn, task, workspace=str(workspace)) is False


def test_body_without_paths_is_not_reported(kanban_home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Summarise the incident report for the week",
                             workspace_kind="scratch")
        task = kb.get_task(conn, tid)
        assert task is not None
        assert ksd.diagnose_scratch_workspace(conn, task, workspace=str(workspace)) is False


def test_scratch_finding_is_written_once(kanban_home, tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Change src/app.py", workspace_kind="scratch")
        task = kb.get_task(conn, tid)
        assert task is not None
        for _ in range(3):
            ksd.diagnose_scratch_workspace(conn, task, workspace=str(workspace))
        kinds = _kinds(conn, tid)
    assert kinds.count(ksd.SCRATCH_PATHS_EVENT) == 1


def test_dispatch_reports_scratch_workspace_and_still_spawns(
    kanban_home, profile_home, monkeypatch, all_assignees_spawnable,
):
    """End to end: the card keeps its scratch workspace, is spawned, and says why that is risky."""
    monkeypatch.setattr(ksd, "assignee_profile_home", lambda _assignee: profile_home)
    with kbc.connect() as conn:
        tid = kb.create_task(conn, title="demo", assignee="default",
                             body="Fix src/app.py, then run ./scripts/test.sh",
                             workspace_kind="scratch")
        res = kbd.dispatch_once(conn, dry_run=False, spawn_fn=lambda _task, _ws: 4242)
        task = kb.get_task(conn, tid)
        payloads = [event.payload for event in kb.list_events(conn, tid)
                    if event.kind == ksd.SCRATCH_PATHS_EVENT]
    assert [row[0] for row in res.spawned] == [tid]
    assert task is not None and task.workspace_kind == "scratch"
    assert len(payloads) == 1
    assert payloads[0] is not None
    assert "src/app.py" in payloads[0]["paths"]
