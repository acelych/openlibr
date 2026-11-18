"""LibView observation values own their shape and cache invariants."""

from pathlib import Path

import pytest

from libview.admin.settings import StateFacts
from libview.library import KNOWLEDGE_FILES, DiskState
from libview.monitor import Snapshot
from libview.runs import _LogIndex


pytestmark = pytest.mark.unit


def snapshot(**overrides):
    values = {
        "id": "snap-test",
        "origin": "disk",
        "graph": None,
        "contents": {},
        "baseContents": None,
        "diskContents": None,
        "headContents": None,
        "head": None,
        "runId": None,
        "revision": None,
        "checkpointPresent": False,
        "pending": False,
        "issues": [],
        "consistent": True,
        "observedAt": "2026-01-01T00:00:00.000Z",
        "changeCounts": None,
        "gitInfo": {},
    }
    values.update(overrides)
    return Snapshot(**values)


def test_state_facts_validate_observation_flags():
    assert StateFacts(True, None, False).checkpointPresent is True
    with pytest.raises(TypeError, match="checkpointPresent"):
        StateFacts(1, None, None)
    with pytest.raises(TypeError, match="problem"):
        StateFacts(False, 1, None)
    with pytest.raises(TypeError, match="lockHeld"):
        StateFacts(False, None, "held")


def test_disk_state_requires_knowledge_files_and_marks_cacheability():
    contents = {name: "" for name in KNOWLEDGE_FILES}
    with pytest.raises(ValueError, match="knowledge files"):
        DiskState({}, None, [], True, None, ())
    assert DiskState(contents, None, [], True, None, ()).cacheable is True
    assert DiskState(contents, None, [], True, None, (), readable=False).cacheable is False
    with pytest.raises(TypeError, match="statKey"):
        DiskState(contents, None, [], True, None, [])


def test_snapshot_validates_origin_and_observation_shape():
    assert snapshot().origin == "disk"
    with pytest.raises(ValueError, match="origin"):
        snapshot(origin="unknown")
    with pytest.raises(TypeError, match="revision"):
        snapshot(revision=True)
    with pytest.raises(TypeError, match="issues"):
        snapshot(issues="issue")
    with pytest.raises(ValueError, match="observedAt"):
        snapshot(observedAt="")


def test_log_index_owns_incremental_log_state():
    index = _LogIndex(Path("run.log"))
    index.reset((1, 2), b'{')
    index.appendEvent({"runId": "run-1", "message": "first"})
    index.advance(b'{"runId": "run-1"}\n')
    index.addIssue("unreadable tail")
    assert index.runId == "run-1"
    assert index.offset == len(b'{"runId": "run-1"}\n')
    assert [event["message"] for event in index.events] == ["first"]
    assert index.issues == ["unreadable tail"]
    with pytest.raises(TypeError, match="Path"):
        _LogIndex("run.log")
    with pytest.raises(TypeError, match="objects"):
        index.appendEvent([])
    with pytest.raises(ValueError, match="nonempty"):
        index.addIssue("")
