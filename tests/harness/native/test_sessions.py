"""Snapshot failures must not leave a session permanently marked active."""

import pytest

import openlibr.agent.harness.native.sessions as sessionsModule
from openlibr.agent.harness.native import SessionStore


pytestmark = pytest.mark.unit


def failSnapshot(value):
    raise RuntimeError("snapshot failed")


def test_commit_snapshot_failure_preserves_history_and_caller_ownership(monkeypatch):
    store = SessionStore()
    sessionID, _ = store.acquire(None, ("fingerprint",))
    store.commit(sessionID, [{"role": "user", "content": "old"}])
    with monkeypatch.context() as patch:
        patch.setattr(sessionsModule, "deepcopy", failSnapshot)
        with pytest.raises(RuntimeError, match="snapshot failed"):
            store.commit(sessionID, [{"role": "user", "content": "new"}])
    assert store.isActive(sessionID)
    assert store.messages(sessionID) == [{"role": "user", "content": "old"}]
    with pytest.raises(RuntimeError, match="already running"):
        store.acquire(sessionID, ("fingerprint",))
    store.release(sessionID)
    assert store.acquire(sessionID, ("fingerprint",))[0] == sessionID
    store.release(sessionID)


def test_acquire_snapshot_failure_does_not_mark_session_active(monkeypatch):
    store = SessionStore()
    sessionID, _ = store.acquire(None, ("fingerprint",))
    store.commit(sessionID, [{"role": "user", "content": "old"}])
    store.release(sessionID)
    with monkeypatch.context() as patch:
        patch.setattr(sessionsModule, "deepcopy", failSnapshot)
        with pytest.raises(RuntimeError, match="snapshot failed"):
            store.acquire(sessionID, ("fingerprint",))
    assert not store.isActive(sessionID)
    sessionID, history = store.acquire(sessionID, ("fingerprint",))
    assert history == [{"role": "user", "content": "old"}]
    store.release(sessionID)


def test_history_publication_does_not_release_session_ownership():
    store = SessionStore()
    sessionID, _ = store.acquire(None, ("fingerprint",))
    store.commit(sessionID, [{"role": "assistant", "content": "answer"}])
    with pytest.raises(RuntimeError, match="already running"):
        store.acquire(sessionID, ("fingerprint",))
    store.release(sessionID)
    acquired, messages = store.acquire(sessionID, ("fingerprint",))
    assert acquired == sessionID
    assert messages == [{"role": "assistant", "content": "answer"}]
    store.release(sessionID)
