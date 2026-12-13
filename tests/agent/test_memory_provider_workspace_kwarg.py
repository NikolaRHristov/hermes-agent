"""The workspace must reach the memory provider at init time.

`_memory_provider_init_kwargs` runs ~900 lines before `agent.session_cwd` is assigned, so a
provider that scopes by repository (Hindsight's `{project}` bank template) received no cwd on the
desktop and silently fell back to its static bank. Measured on three sessions in a row.
"""

from __future__ import annotations

from agent import agent_init_memory_provider
from agent.runtime_cwd import clear_session_cwd, set_session_cwd

REPO = "/Volumes/CORSAIR/Developer/macOS/Application/NikolaRHristov/Memory"


class _SessionDb:
    @staticmethod
    def get_session_title(*_a):
        return None

    @staticmethod
    def get_session_list_row(*_a):
        return {}

    @staticmethod
    def latest_message_row_id(*_a, **_k):
        return None


class FakeAgent:
    """Only what the kwargs builder reads; anything else private reads as absent."""

    session_id = "s1"
    session_cwd = None  # the desktop's state at provider-init time
    memory_agent_context = None
    notice_callback = None
    _session_db = _SessionDb()

    def __getattr__(self, name):
        if not name.startswith("_"):
            raise AttributeError(name)


def test_the_declared_workspace_reaches_the_provider():
    set_session_cwd(REPO)
    try:
        kwargs = agent_init_memory_provider._memory_provider_init_kwargs(FakeAgent(), "desktop")
    finally:
        clear_session_cwd()
    assert kwargs["cwd"] == REPO


def test_an_assigned_session_cwd_still_wins():
    """A session that has already adopted a workspace keeps it, even inside another scope."""
    agent = FakeAgent()
    agent.session_cwd = "/tmp/adopted"
    set_session_cwd(REPO)
    try:
        kwargs = agent_init_memory_provider._memory_provider_init_kwargs(agent, "desktop")
    finally:
        clear_session_cwd()
    assert kwargs["cwd"] == "/tmp/adopted"


def test_no_workspace_passes_nothing():
    """No cwd is the honest answer outside a workspace - the provider's own fallback then applies."""
    clear_session_cwd()
    kwargs = agent_init_memory_provider._memory_provider_init_kwargs(FakeAgent(), "desktop")
    assert "cwd" not in kwargs
