"""A card must LOAD the skills the previous card rewrote, not just see their names.

The skills index carries a name and a one-line description; a rewrite of a body or of a bundled
reference changes neither. These tests pin the decision that turns such a rewrite into a preload.
"""
import os
import time

from agent import skill_utils


def _skill(root, name, *, age_hours=0.0, reference=None):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\nbody\n", encoding="utf-8")
    if reference is not None:
        (d / "references").mkdir(exist_ok=True)
        (d / "references" / "note.md").write_text(reference, encoding="utf-8")
    stamp = time.time() - age_hours * 3600
    for path in d.rglob("*.md"):
        os.utime(path, (stamp, stamp))
    return d


def test_reference_edit_makes_the_skill_fresh(tmp_path):
    _skill(tmp_path, "aged", age_hours=100)
    _skill(tmp_path, "rewritten", age_hours=1, reference="new body")
    names = skill_utils.fresh_skill_names(roots=[(skill_utils.TIER_LOCAL, tmp_path)], window_hours=48, limit=3)
    assert names == ["rewritten"]


def test_skill_outside_the_window_is_not_fresh(tmp_path):
    _skill(tmp_path, "aged", age_hours=100)
    assert skill_utils.fresh_skill_names(roots=[(skill_utils.TIER_LOCAL, tmp_path)], window_hours=48, limit=3) == []


def test_higher_tier_copy_wins_even_when_it_is_stale(tmp_path):
    """skill_view would load the higher-tier copy, so preloading the fresh lower one would lie."""
    higher, lower = tmp_path / "higher", tmp_path / "lower"
    _skill(higher, "same", age_hours=100)
    _skill(lower, "same", age_hours=1)
    names = skill_utils.fresh_skill_names(
        roots=[(skill_utils.TIER_CREATE_DIR, higher), (skill_utils.TIER_LOCAL, lower)],
        window_hours=48, limit=3)
    assert names == []


def test_limit_keeps_the_newest(tmp_path):
    _skill(tmp_path, "older", age_hours=10)
    _skill(tmp_path, "newest", age_hours=1)
    names = skill_utils.fresh_skill_names(roots=[(skill_utils.TIER_LOCAL, tmp_path)], window_hours=48, limit=1)
    assert names == ["newest"]


def test_zero_limit_disables_the_preload(tmp_path):
    _skill(tmp_path, "rewritten", age_hours=1)
    assert skill_utils.fresh_skill_names(roots=[(skill_utils.TIER_LOCAL, tmp_path)], window_hours=48, limit=0) == []


def test_claim_merges_fresh_skills_without_duplicates(monkeypatch):
    from gateway import session_kanban
    monkeypatch.setattr(skill_utils, "fresh_auto_load_enabled", lambda: True)
    monkeypatch.setattr(skill_utils, "fresh_skill_names", lambda **_: ["b", "c"])
    assert session_kanban._with_fresh_skills(["a", "b"], "/tmp/ws") == ["a", "b", "c"]
