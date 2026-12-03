"""agent.skill_toc: the map a preloaded skill is rendered as.

The renderer is pure: it reads the SKILL.md text it is handed, so these tests
need no home, no config and no skill directory on disk.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.skill_toc import Heading, headings, render_skill_toc, toc_available, toc_format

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


def _skill(content: str, name: str = "probe", path: str = "/tmp/probe/SKILL.md") -> dict:
    return {"name": name, "description": "Test skill.", "content": content, "path": path}


class TestHeadings:
    def test_skips_frontmatter_and_fenced_comments(self):
        content = "---\nname: x\ndescription: d\n---\n\n## Alpha\n\n```bash\n# not a heading\n```\n\n### Beta\n"
        assert [(h.level, h.line, h.title) for h in headings(content)] == [(2, 6, "Alpha"), (3, 12, "Beta")]

    def test_line_numbers_point_at_the_heading_line(self):
        content = f"---\nname: x\ndescription: d\n---\n\n{_BIG_BODY}\n"
        lines = content.splitlines()
        for anchor in headings(content):
            assert lines[anchor.line - 1].lstrip("#").strip() == anchor.title

    def test_flat_h1_skill_falls_back_to_h1_anchors(self):
        found = headings("---\nname: x\ndescription: d\n---\n\n# One\n\ntext\n\n# Two\n")
        assert [(h.level, h.title) for h in found] == [(1, "One"), (1, "Two")]

    def test_unterminated_frontmatter_is_treated_as_body(self):
        assert headings("---\nname: x\n\n## Real\n") == [Heading(2, 4, "Real")]


class TestFormat:
    @pytest.mark.parametrize(
        ("cfg", "expected"),
        [
            ({}, "toc"),
            ({"preload_format": "toc"}, "toc"),
            ({"preload_format": "FULL"}, "full"),
            ({"preload_format": "body"}, "full"),
            ({"preload_format": "nonsense"}, "toc"),
        ],
    )
    def test_normalisation(self, cfg, expected):
        assert toc_format(cfg) == expected


class TestAvailability:
    def test_big_skill_with_anchors_gets_a_map(self):
        assert toc_available(f"---\nname: x\n---\n\n{_BIG_BODY}\n") is True

    def test_small_skill_does_not(self):
        assert toc_available("## One\n\nSMALL\n\n## Two\n\nmore\n") is False

    def test_single_heading_does_not(self):
        assert toc_available("---\nname: x\n---\n\n## Only\n\n" + "x" * 2000 + "\n") is False


class TestRender:
    def test_map_carries_ranges_and_instructions_not_the_body(self):
        content = f"---\nname: probe\ndescription: Test skill.\n---\n\n{_BIG_BODY}\n"
        anchors = headings(content)
        out = render_skill_toc(_skill(content), Path("/tmp/probe"), "[IMPORTANT: note]")
        assert BODY_SENTINEL not in out
        assert out.startswith("[IMPORTANT: note]")
        assert "Sections (line range, then the heading):" in out
        assert f"  {anchors[0].line}-{anchors[1].line - 1}  ## When to Use" in out
        assert f"  {anchors[-1].line}-{len(content.splitlines())}  ## Pitfalls" in out
        assert 'read_file("/tmp/probe/SKILL.md"' in out
        assert 'skill_view(name="probe")' in out
        assert "A section you have not read is a section you do not know" in out

    def test_absolute_path_wins_over_the_skills_dir_relative_one(self):
        content = f"---\nname: probe\n---\n\n{_BIG_BODY}\n"
        out = render_skill_toc(_skill(content, path="probe/SKILL.md"), Path("/abs/probe"), "[n]")
        assert "File: /abs/probe/SKILL.md" in out
        assert 'read_file("/abs/probe/SKILL.md"' in out

    def test_extra_parts_ride_between_map_and_instructions(self):
        content = f"---\nname: probe\n---\n\n{_BIG_BODY}\n"
        out = render_skill_toc(_skill(content), Path("/tmp/probe"), "[n]", extra_parts=["[Skill config: k=v]"])
        assert out.index("[Skill config: k=v]") < out.index("How to use this map:")
