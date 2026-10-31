from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from libview.runs import ConfigBinding, RunReader, loadConfig
from .conftest import makeLog, writeConfig


pytestmark = pytest.mark.integration


def test_real_log_replay_has_five_stages_and_unknown_operation(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    path = makeLog(tmp_path / "logs")
    binding = loadConfig(config.configFile)
    reader = RunReader()
    state = reader.readState(binding)
    runs = reader.listRuns(binding, state)
    assert len(runs) == 1
    run = runs[0]
    assert run["runId"] == "run-replay"
    assert run["operation"] is None
    assert run["historical"] is True
    assert run["status"] == "succeeded"
    assert run["startedAt"].startswith("2026-01-01T00:00:01")
    assert run["endedAt"].startswith("2026-01-01T00:00:11")
    assert run["checkpointPresent"] is False
    index = reader.logIndex(path)
    stages = reader.stages(index.events, run, "stopped")
    assert [stage["id"] for stage in stages] == [
        "initialize_experience", "question_experiences", "reorganize_prior",
        "retag_experiences", "edit_facts",
    ]
    assert all(stage["status"] == "completed" for stage in stages)
    assert stages[1]["actions"] == ["judge_current"]
    assert stages[2]["enteredAt"].startswith("2026-01-01T00:00:05")
    assert stages[2]["endedAt"].startswith("2026-01-01T00:00:07")
    events = reader.events(index, 3)
    assert [item["event"] for item in events] == ["run_finished", "state_changed", "state_changed"]
    assert events[0]["trigger"] == "fixture"
    assert events[0]["activity"] == "edit_facts"
    assert events[0]["action"] == "edit_description"
    assert events[0]["invocationId"] == "invocation-replay"


def test_log_replacement_is_detected(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    path = tmp_path / "logs" / "20260101T000000.000000Z.log"
    path.parent.mkdir(parents=True)
    first = {
        "timestamp": "2026-01-01T00:00:01.000Z", "level": "INFO",
        "owner": "test", "message": "first", "event": "run_started",
        "runId": "run-one", "invocationId": None, "seq": 1,
        "data": {"to": {"status": "initializing", "activity": None, "action": None}},
    }
    path.write_text(json.dumps(first) + "\n", encoding="utf-8")
    binding = loadConfig(config.configFile)
    reader = RunReader()
    index = reader.logIndex(path)
    assert index.runId == "run-one"
    replacement = {
        "timestamp": "2026-01-01T00:00:02.000Z", "level": "INFO",
        "owner": "test", "message": "replacement", "event": "run_started",
        "runId": "run-two", "invocationId": None, "seq": 1,
        "data": {"to": {"status": "initializing", "activity": None, "action": None}},
    }
    path.write_text(json.dumps(replacement) + "\n", encoding="utf-8")
    index = reader.logIndex(path)
    assert index.runId == "run-two"
    assert [item["message"] for item in index.events] == ["replacement"]


def test_partial_log_line_is_not_consumed_until_complete(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    path = tmp_path / "logs" / "20260101T000000.000000Z.log"
    path.parent.mkdir(parents=True)
    record = {
        "timestamp": "2026-01-01T00:00:01.000Z", "level": "INFO",
        "owner": "test", "message": "partial", "event": "run_started",
        "runId": "run-partial", "invocationId": None, "seq": 1,
        "data": {"to": {"status": "initializing", "activity": None, "action": None}},
    }
    text = json.dumps(record)
    path.write_text(text[:20], encoding="utf-8")
    binding = loadConfig(config.configFile)
    reader = RunReader()
    assert reader.logIndex(path).events == []
    with path.open("a", encoding="utf-8") as stream:
        stream.write(text[20:] + "\n")
    index = reader.logIndex(path)
    assert len(index.events) == 1
    assert index.runId == "run-partial"



def _customLog(tmp_path, transitions):
    library = tmp_path / "library"
    library.mkdir(exist_ok=True)
    config = writeConfig(tmp_path, library)
    logs = tmp_path / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "20260102T000000.000000Z.log"
    start = datetime(2026, 1, 2, tzinfo=timezone.utc)
    previous = (None, None, None)
    records = []
    for index, (status, activity, action, trigger, current) in enumerate(transitions, start=1):
        timestamp = (start + timedelta(seconds=index)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        event = "run_started" if index == 1 else "run_finished" if status in {
            "succeeded", "incomplete", "failed", "cancelled",
        } else "state_changed"
        data = {
            "from": {"status": previous[0], "activity": previous[1], "action": previous[2]},
            "to": {"status": status, "activity": activity, "action": action},
            "trigger": trigger,
            "revision": index,
            "current": current,
            "progress": {},
            "reason": None,
        }
        records.append({
            "timestamp": timestamp, "level": "INFO", "owner": "fixture",
            "message": "Run state published", "event": event,
            "runId": "run-evidence", "invocationId": None, "seq": index,
            "data": data,
        })
        previous = (status, activity, action)
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )
    binding = loadConfig(config.configFile)
    reader = RunReader()
    state = reader.readState(binding)
    run = reader.listRuns(binding, state)[0]
    return reader, reader.logIndex(path), run


def test_missing_logs_do_not_fill_completed_stages(tmp_path):
    reader, index, run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "edit_facts", "edit_description", "fixture", None),
        ("succeeded", "edit_facts", "edit_description", "fixture", None),
    ])
    stages = reader.stages(index.events, run, "stopped")
    assert [stage["status"] for stage in stages] == [
        "pending", "pending", "pending", "pending", "stopped",
    ]
    assert all(stage["status"] != "completed" for stage in stages)


def test_active_stage_without_finish_evidence_is_not_completed(tmp_path):
    reader, index, run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "initialize_experience", "prepare_input", "fixture", None),
        ("running", "initialize_experience", "tag_fact", "fixture", None),
    ])
    stages = reader.stages(index.events, run, "running")
    assert stages[0]["status"] == "active"
    assert stages[0]["status"] != "completed"
    assert all(stage["status"] == "pending" for stage in stages[1:])


def test_explicit_evidence_completes_stages_even_after_finalize_failure(tmp_path):
    complete = {"complete": True, "runtimeStatus": "succeeded"}
    reader, index, run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "initialize_experience", "prepare_input", "fixture", None),
        ("running", "initialize_experience", "tag_fact", "agent_state_finished", complete),
        ("running", "question_experiences", "judge_current", "state_advanced", None),
        ("running", "reorganize_prior", "reorganize_tags", "state_advanced", None),
        ("running", "edit_facts", "edit_description", "fixture", None),
        ("running", "edit_facts", "edit_description", "agent_state_finished", complete),
        ("failed", "edit_facts", "edit_description", "fixture", None),
    ])
    stages = {stage["id"]: stage for stage in reader.stages(index.events, run, "stopped")}
    assert stages["initialize_experience"]["status"] == "completed"
    assert stages["question_experiences"]["status"] == "completed"
    assert stages["reorganize_prior"]["status"] != "completed"
    assert stages["retag_experiences"]["status"] != "completed"
    assert stages["edit_facts"]["status"] == "completed"
    assert stages["edit_facts"]["endedAt"].startswith("2026-01-02T00:00:07")
