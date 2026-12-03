"""Preloaded skills arrive as a table of contents, not a body (skills.preload_format).

A preload is a pin, not a read: it used to paste the whole SKILL.md into the
system prompt (~31k tokens for a six-skill bundle). The map keeps the pin and
drops the prose, leaving one read_file(offset, limit) per section.

The renderer itself is covered by tests/agent/test_skill_toc.py; these tests
drive it through the two real preload entry points.
"""

from __future__ import annotations

from unittest.mock import patch

from agent.skill_toc import headings

BODY_SENTINEL = "BODY_SENTINEL_DO_NOT_INLINE"

# Over the map's size floor, with three anchors to draw.
_BIG_BODY = "\n\n".join(
    [
        "## When to Use\n\n"
        + "\n".join(f"Use-line {i}: a paragraph long enough that the body is worth mapping." for i in range(12)),
        "### Procedure\n\n" + "\n".join(f"Step {i}: do the thing carefully, in order, every time." for i in range(12)),
        "## Pitfalls\n\n" + f"{BODY_SENTINEL}\n" + "\n".join(f"Pitfall {i}: check the thing first." for i in range(12)),
    ]
)


def _write_skill(root, name, body, description="Test skill."):
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    path = skill_dir / "SKILL.md"
    path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n", encoding="utf-8")
    return path


class TestPreloadPrompt:
    def test_default_is_a_map_not_the_body(self, tmp_path):
        from agent.skill_commands import build_preloaded_skills_prompt

        _write_skill(tmp_path, "big-skill", _BIG_BODY)
        with patch("tools.skills_tool.SKILLS_DIR", tmp_path):
            prompt, loaded, missing = build_preloaded_skills_prompt(["big-skill"], task_id="s1")
        assert loaded == ["big-skill"] and missing == []
        assert "TABLE OF CONTENTS" in prompt
        assert "How to use this map:" in prompt
        assert 'skill_view(name="big-skill")' in prompt
        assert "Sections (line range, then the heading):" in prompt
        assert BODY_SENTINEL not in prompt, "the map must not carry the body"

    def test_map_ranges_are_read_file_ready(self, tmp_path):
        from agent.skill_commands import build_preloaded_skills_prompt

        path = _write_skill(tmp_path, "big-skill", _BIG_BODY)
        text = path.read_text(encoding="utf-8")
        anchors = headings(text)
        with patch("tools.skills_tool.SKILLS_DIR", tmp_path):
            prompt, _, _ = build_preloaded_skills_prompt(["big-skill"], task_id="s1")
        # First section: starts at its heading, ends the line before the next one.
        assert f"  {anchors[0].line}-{anchors[1].line - 1}  ## When to Use" in prompt
        # Last section runs to end of file.
        assert f"  {anchors[-1].line}-{len(text.splitlines())}  ## Pitfalls" in prompt

    def test_full_restores_body_injection(self, tmp_path, monkeypatch):
        import agent.skill_commands as sc

        _write_skill(tmp_path, "big-skill", _BIG_BODY)
        monkeypatch.setattr(sc, "_load_skills_config", lambda: {"preload_format": "full"})
        with patch("tools.skills_tool.SKILLS_DIR", tmp_path):
            prompt, _, _ = sc.build_preloaded_skills_prompt(["big-skill"], task_id="s1")
        assert BODY_SENTINEL in prompt
        assert "TABLE OF CONTENTS" not in prompt

    def test_auto_load_path_uses_the_same_map(self, tmp_path):
        from agent.skill_commands import build_auto_load_prompt

        home = tmp_path / "profile-home"
        _write_skill(home / "skills", "pinned-skill", _BIG_BODY)
        (home / "config.yaml").write_text("skills:\n  auto_load: ['pinned-skill']\n", encoding="utf-8")
        prompt, loaded, missing = build_auto_load_prompt(task_id="s1", home_override=home)
        assert loaded == ["pinned-skill"] and missing == []
        assert "TABLE OF CONTENTS" in prompt
        assert BODY_SENTINEL not in prompt


class TestFallbacks:
    def test_small_skill_arrives_in_full_and_says_so(self, tmp_path):
        """A map larger than the body is not a map, and the note must not claim one."""
        from agent.skill_commands import build_preloaded_skills_prompt

        _write_skill(tmp_path, "tiny", "## One\n\nSMALL_BODY_SENTINEL\n\n## Two\n\nmore\n")
        with patch("tools.skills_tool.SKILLS_DIR", tmp_path):
            prompt, _, _ = build_preloaded_skills_prompt(["tiny"], task_id="s1")
        assert "SMALL_BODY_SENTINEL" in prompt
        assert "TABLE OF CONTENTS" not in prompt
        assert "preloaded" in prompt
