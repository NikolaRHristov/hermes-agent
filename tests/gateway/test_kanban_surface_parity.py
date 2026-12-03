"""A managed kanban worker runs the surface its card's directory would get.

The owner's rule is that worker cards ARE normal cards: ``hermes --yolo --tui --in <dir>`` and the
worker of a card in ``<dir>`` must derive the same agent. This compares the two constructions - the
in-process turn's ``_build_fresh_agent`` and the worker's ``managed_worker.execute`` - instead of
restating a list of flags, so a surface that drifts apart again fails here.
"""
import json
import os
import sys
import threading
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from hermes_cli import _early_recovery

# Importing the agent pulls ``agent.legacy_cli``, which at module scope asks whether an interrupted
# ``hermes update`` left a marker in the checkout. That question is not this test's subject, and the
# answer stats git metadata: a worktree's ``.git`` lives inside the primary checkout, where the
# home-I/O guard refuses the read. Answer it before the import, so the comparison stays about
# surfaces and the test runs anywhere the branch is checked out.
_early_recovery.restore_interrupted_pull = lambda *_a, **_k: False

# Imported at collection, before the home-I/O guard: ``policy.run_budget_seconds`` reads this module,
# and its import chain loads hermes_bootstrap, which looks for a PM payload manifest on disk.
import agent.agent_init

URL = 'http://127.0.0.1:9/v1'


def _config():
    return {'model': {'default': 'fixture', 'provider': 'custom', 'base_url': URL},
            'platform_toolsets': {'cli': ['terminal', 'file', 'todo']},
            'agent': {'max_turns': 7}}


def _policies(tmp_path):
    """The two launch policies for one directory: an interactive TUI session and a card's worker."""
    from gateway.session_policy import build_policy

    params = {'cwd': str(tmp_path), 'model': 'fixture', 'provider': 'custom', 'base_url': URL}
    return (build_policy({**params, 'source': 'tui'}, _config()),
            build_policy({**params, 'source': 'kanban'}, _config(), workspace_posture=True))


def _interactive_kwargs(policy, monkeypatch):
    """What the in-process turn passes to ``AIAgent`` for *policy* (``session_execution``)."""
    from gateway.session_execution import GatewaySessionAgentMixin

    captured = {}

    class Agent:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    ctx = SimpleNamespace(
        AIAgent=Agent, session_id='sid', session_key='key', user_config={},
        source=SimpleNamespace(user_id='u', chat_id='c', user_id_alt=None, user_name=None, chat_name=None,
                               chat_type=None, thread_id=None, platform=None),
        enabled_toolsets=list(policy.toolsets), disabled_toolsets=None)
    runner = SimpleNamespace(_refresh_fallback_model=lambda: None, persistence=None)
    # gateway.run pulls the payload bootstrap, which reads the real home; the checkpoint kwargs it
    # contributes are transport, not surface policy, so a stub keeps this test off the disk.
    monkeypatch.setitem(sys.modules, 'gateway.run', SimpleNamespace(_checkpoint_agent_kwargs=lambda _config: {}))
    monkeypatch.setattr('gateway.session_policy.policy_for_source', lambda *_a: policy)
    monkeypatch.setattr('gateway.session_worker_construct.session_prefill', lambda *_a: None)
    monkeypatch.setattr('gateway.session_authorities.active_authority', lambda _runner: None)
    GatewaySessionAgentMixin._build_fresh_agent(
        SimpleNamespace(_ctx=ctx, _runner=runner),
        {'model': 'fixture', 'runtime': {'provider': 'custom', 'base_url': URL, 'api_key': 'k'},
         'service_tier': None, 'request_overrides': None},
        policy.agent_platform, None, policy.max_turns, None, {}, policy.ignore_rules)
    return captured


def _worker_kwargs(policy, tmp_path, monkeypatch):
    """What ``managed_worker.execute`` passes to ``AIAgent`` for the same policy."""
    from agent import managed_worker as worker

    captured = {}

    class Agent:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            self.session_prompt_tokens = self.session_completion_tokens = 0

        def run_conversation(self, text, **_kwargs):
            return {'final_response': 'ok', 'completed': True}

    class Store:
        def __init__(self, *_a): pass
        def get_messages_as_conversation(self, _sid): return []
        def flush_token_counts(self): pass
        def finish(self): pass
        def close(self): pass

    class Controls:
        def __init__(self, *_a):
            self.stopped, self.finish = threading.Event(), threading.Event()
            self.finish.set()
        def approval(self, _data): pass
        def clarify(self, _questions): pass

    frame = {'version': 1, 'home': str(tmp_path), 'policy': asdict(policy), 'api_key': None, 'text': 'hi',
             'route': 'kanban-parity', 'user_id': 'u', 'chat_id': 'c', 'turn_author': None,
             'safe_mode': False, 'ignore_user_config': False,
             'scope': {'profile_id': str(tmp_path), 'session_id': 'sid', 'execution_id': 'x', 'generation': 1,
                       'pid': os.getpid(), 'birth': 0, 'secret': 's', 'epoch': 1}}
    monkeypatch.setattr(worker, 'bind_worker_policy', lambda _frame: None)
    monkeypatch.setattr(worker, 'discover_profile_mcp', lambda _policy: None)
    monkeypatch.setattr(worker, 'retire_agent', lambda _agent: None)
    monkeypatch.setattr(worker, 'WorkerControls', Controls)
    monkeypatch.setattr('agent.runtime_session_store.WorkerRPC', lambda _home: lambda *_a, **_k: {'owner_epoch': 1})
    monkeypatch.setattr('agent.runtime_session_store.RuntimeSessionStore', Store)
    monkeypatch.setattr('gateway.session_kanban.bind_worker_context', lambda _frame: None)
    monkeypatch.setattr('terminal_backends.process_registry.process_registry.recover_from_checkpoint', lambda: None)
    monkeypatch.setattr('run_agent.AIAgent', Agent)
    monkeypatch.setattr('agent.title_generator.wait_for_title_upgrades', lambda: None)
    worker.execute(frame, SimpleNamespace(send=lambda _kind, **_payload: None))
    return captured


# Documented, deliberate differences: a worker's turn is finite and has no terminal. Everything else
# a policy decides must be identical, and a key added to one construction only shows up here.
_DELIBERATE = {'quiet_mode', 'skip_background_review'}
# Not surface policy: route, session identity, callbacks and the per-turn inputs both sides carry.
_TRANSPORT = {'model', 'provider', 'base_url', 'api_key', 'api_mode', 'session_db', 'session_id',
              'gateway_session_key', 'user_id', 'chat_id', 'user_id_alt', 'user_name', 'chat_name',
              'chat_type', 'thread_id', 'persistence', 'stream_delta_callback',
              'clarify_callback', 'tool_start_callback', 'tool_complete_callback', 'fallback_model',
              'prefill_messages', 'ephemeral_system_prompt', 'disabled_toolsets', 'verbose_logging',
              'service_tier', 'request_overrides', 'openrouter_min_coding_score',
              'checkpoints_enabled', 'checkpoint_max_snapshots',
              'checkpoint_max_total_size_mb', 'checkpoint_max_file_size_mb'}


def test_a_kanban_worker_and_a_tui_session_derive_the_same_agent(tmp_path, monkeypatch):
    tui, kanban = _policies(tmp_path)
    interactive = _interactive_kwargs(tui, monkeypatch)
    worker = _worker_kwargs(kanban, tmp_path, monkeypatch)

    shared = (set(interactive) & set(worker)) - _DELIBERATE - _TRANSPORT
    assert shared, "the two constructions share no policy-derived argument: the harness is stale"
    assert {key: worker[key] for key in shared} == {key: interactive[key] for key in shared}
    assert set(interactive) - set(worker) - _TRANSPORT == set(), "a worker silently dropped an argument"
    assert set(worker) - set(interactive) - _TRANSPORT - _DELIBERATE == set()

    # The two deliberate differences, pinned by behaviour rather than by a flag list elsewhere.
    assert worker['quiet_mode'] is True and worker['skip_background_review'] is True


def test_the_worker_runs_the_interactive_surface_not_a_one_shot(tmp_path):
    from gateway.session_policy import policy_surface

    tui, kanban = _policies(tmp_path)
    assert policy_surface('kanban') == 'tui'
    assert kanban.agent_platform == tui.agent_platform == 'tui'
    # Stored provenance stays the worker's own: listings and the ledger read these.
    assert (kanban.source, kanban.platform) == ('kanban', 'kanban')
    # The interactive surface's own toolset comes along; a one-shot never had it.
    assert set(kanban.toolsets) == set(tui.toolsets)
    assert 'project' in kanban.toolsets
    assert kanban.coding_posture == tui.coding_posture


def test_a_worker_receipt_from_before_the_surface_had_a_name_still_restores(tmp_path):
    from gateway.session_policy import restore_policy

    _tui, kanban = _policies(tmp_path)
    stored = asdict(kanban)
    stored['platform'] = 'cli'  # what every receipt written before this change carries
    assert restore_policy(stored).source == 'kanban'
    assert restore_policy(asdict(kanban)).platform == 'kanban'


def test_the_worker_and_an_interactive_session_read_the_same_project_context(tmp_path):
    """The user-visible half of parity: one directory, one prompt - including the nested documents
    a root-level session now discovers."""
    from agent.prompt_builder import build_context_files_prompt

    (tmp_path / '.git').mkdir()
    (tmp_path / 'AGENTS.md').write_text('Root rules.')
    (tmp_path / 'pkg').mkdir()
    (tmp_path / 'pkg' / 'AGENTS.md').write_text('Package rules.')
    tui, kanban = _policies(tmp_path)
    assert build_context_files_prompt(cwd=kanban.cwd, skip_soul=True) == \
        build_context_files_prompt(cwd=tui.cwd, skip_soul=True)
    assert 'Package rules.' in build_context_files_prompt(cwd=kanban.cwd, skip_soul=True)
