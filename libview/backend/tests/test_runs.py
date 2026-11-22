from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from openlibr.config import Config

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


def test_task_consumed_projects_previous_action_and_last_item(tmp_path):
    reader, index, _run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "reorganize_prior", "reorganize_tags", "agent_state_started", {
            "invocationId": "invocation-1", "itemId": None,
        }),
        ("running", "reorganize_prior", "edit_derived", "task_consumed", {
            "invocationId": "invocation-1", "itemId": "exp-next",
            "lastTaskId": "task-1", "lastItemId": "exp-consumed",
        }),
        ("running", "retag_experiences", "tag_derived", "state_advanced", {
            "invocationId": None, "itemId": "exp-derived",
        }),
    ])
    events = reader.events(index, 10)
    consumed = next(item for item in events if item["trigger"] == "task_consumed")
    assert (consumed["activity"], consumed["action"], consumed["itemId"]) == (
        "reorganize_prior", "reorganize_tags", "exp-consumed",
    )
    advanced = next(item for item in events if item["trigger"] == "state_advanced")
    assert (advanced["activity"], advanced["action"], advanced["itemId"]) == (
        "retag_experiences", "tag_derived", "exp-derived",
    )


def test_task_consumed_without_object_does_not_substitute_next_item(tmp_path):
    reader, index, _run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "edit_facts", "edit_description", "agent_state_started", {
            "invocationId": "invocation-1", "itemId": "exp-previous",
        }),
        ("running", "edit_facts", "edit_description", "task_consumed", {
            "invocationId": "invocation-1", "itemId": "exp-next",
            "lastTaskId": "task-1",
        }),
        ("running", "edit_facts", "edit_description", "task_consumed", {
            "invocationId": "invocation-1", "itemId": "exp-next",
            "lastTaskId": "task-2", "lastItemId": None,
        }),
        ("running", "edit_facts", "edit_description", "task_consumed", None),
    ])
    consumed = [
        item for item in reader.events(index, 10) if item["trigger"] == "task_consumed"
    ]
    assert len(consumed) == 3
    assert [item["itemId"] for item in consumed] == [None, None, None]
    assert all(item["activity"] == "edit_facts" for item in consumed)
    assert all(item["action"] == "edit_description" for item in consumed)


def test_task_consumed_without_new_markers_keeps_legacy_item_fallback(tmp_path):
    reader, index, _run = _customLog(tmp_path, [
        ("initializing", None, None, "fixture", None),
        ("running", "question_experiences", "judge_current", "agent_state_started", {
            "invocationId": "invocation-1", "itemId": "exp-consumed",
        }),
        ("running", "question_experiences", "judge_current", "task_consumed", {
            "invocationId": "invocation-1", "itemId": "exp-consumed",
        }),
    ])
    consumed = next(
        item for item in reader.events(index, 10) if item["trigger"] == "task_consumed"
    )
    assert consumed["itemId"] == "exp-consumed"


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


def _rawLog(tmp_path, records, name="20260103T000000.000000Z"):
    library = tmp_path / "library"
    library.mkdir(exist_ok=True)
    config = writeConfig(tmp_path, library)
    logs = tmp_path / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / f"{name}.log"
    start = datetime(2026, 1, 3, tzinfo=timezone.utc)
    lines = []
    for index, record in enumerate(records, start=1):
        timestamp = (start + timedelta(seconds=index)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        base = {
            "timestamp": timestamp, "level": "INFO", "owner": "fixture",
            "message": "Run state published", "event": record.get("event"),
            "runId": "run-work", "invocationId": record.get("invocationId"),
            "seq": index, "data": record.get("data", {}),
        }
        base.update(record)
        lines.append(json.dumps(base, ensure_ascii=False) + "\n")
    path.write_text("".join(lines), encoding="utf-8")
    binding = loadConfig(config.configFile)
    reader = RunReader()
    return reader, reader.logIndex(path)


def _stateChange(trigger, *, activity=None, action=None, status="running", current=None):
    return {
        "event": "state_changed",
        "data": {
            "from": {"status": "running", "activity": None, "action": None},
            "to": {"status": status, "activity": activity, "action": action},
            "trigger": trigger, "current": current or {}, "progress": {},
        },
    }


def _finished(status, *, activity=None, action=None, phase=None):
    return {
        "event": "run_finished",
        "data": {
            "from": {"status": "running", "activity": activity, "action": action},
            "to": {"status": status, "activity": activity, "action": action},
            "trigger": "scope_closed",
            "current": {"processingStage": phase},
            "progress": {}, "reason": None,
        },
    }


def test_work_only_skips_technical_events_before_applying_limit(tmp_path):
    business = [
        {
            "event": "workflow_work_completed", "message": f"已处理事实 {index}",
            "data": {
                "activity": "edit_facts", "action": "edit_description",
                "itemId": f"exp-{index}",
            },
        }
        for index in range(3)
    ]
    technical = [
        _stateChange("checkpoint_updated", activity="edit_facts", action="edit_description")
        for _ in range(30)
    ]
    reader, index = _rawLog(tmp_path, [*business, *technical])
    work = reader.events(index, 2, workOnly=True)
    assert [item["event"] for item in work] == [
        "workflow_work_completed", "workflow_work_completed",
    ]
    assert [item["itemId"] for item in work] == ["exp-2", "exp-1"]


def test_work_only_does_not_repeat_task_consumed_with_summary(tmp_path):
    current = {"lastTaskId": "task-1", "lastItemId": "exp-a"}
    reader, index = _rawLog(tmp_path, [
        _stateChange(
            "task_consumed", activity="edit_facts", action="edit_description",
            current=current,
        ),
        {
            "event": "workflow_work_completed", "message": "已更新事实 A",
            "data": {
                "activity": "edit_facts", "action": "edit_description",
                "itemId": "exp-a",
            },
        },
    ])
    work = reader.events(index, 10, workOnly=True)
    assert [item["event"] for item in work] == ["workflow_work_completed"]
    assert work[0]["message"] == "已更新事实 A"
    assert work[0]["itemId"] == "exp-a"


def test_work_only_keeps_task_consumed_for_legacy_logs(tmp_path):
    current = {"lastTaskId": "task-1", "lastItemId": "exp-a"}
    reader, index = _rawLog(tmp_path, [
        _stateChange(
            "task_consumed", activity="edit_facts", action="edit_description",
            current=current,
        ),
    ])
    work = reader.events(index, 10, workOnly=True)
    assert len(work) == 1
    assert work[0]["trigger"] == "task_consumed"
    assert work[0]["message"] == "已处理一项工作"
    assert work[0]["message"] != "Run state published"


def test_work_event_keeps_original_task_attribution(tmp_path):
    reader, index = _rawLog(tmp_path, [
        {
            "event": "workflow_work_completed", "message": "已重组标签",
            "data": {
                "activity": "reorganize_prior", "action": "reorganize_tags",
                "itemId": "exp-original",
            },
        },
        _stateChange(
            "state_advanced", activity="retag_experiences", action="tag_derived",
        ),
    ])
    work = reader.events(index, 10, workOnly=True)
    assert work[0]["activity"] == "reorganize_prior"
    assert work[0]["action"] == "reorganize_tags"
    assert work[0]["itemId"] == "exp-original"


@pytest.mark.parametrize(
    "status, phase, expected",
    [
        ("succeeded", "confirming_commit", "更新完成"),
        ("failed", "committing_knowledge", "提交知识库失败"),
        ("failed", "waiting_agent", "运行失败"),
        ("cancelled", None, "已取消"),
        ("incomplete", None, "未完成"),
    ],
)
def test_run_finished_uses_real_status_and_phase(tmp_path, status, phase, expected):
    reader, index = _rawLog(
        tmp_path, [_finished(status, activity="edit_facts", action="edit_description", phase=phase)],
        name=f"20260103T00000{len(status)}.{phase or 'none'}.Z",
    )
    work = reader.events(index, 10, workOnly=True)
    assert len(work) == 1
    assert work[0]["event"] == "run_finished"
    assert work[0]["message"] == expected
    assert work[0]["activity"] == "edit_facts"
    assert work[0]["action"] == "edit_description"


def test_work_only_never_exposes_legacy_raw_message(tmp_path):
    reader, index = _rawLog(tmp_path, [
        _stateChange("checkpoint_updated", activity="edit_facts", action="edit_description"),
        _finished("failed", activity="edit_facts", action="edit_description", phase="waiting_agent"),
    ])
    work = reader.events(index, 10, workOnly=True)
    assert [item["event"] for item in work] == ["run_finished"]
    assert work[0]["message"] == "运行失败"
    assert all(item["message"] != "Run state published" for item in work)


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


def test_work_only_projects_chat_actions_and_filters_unknown(tmp_path):
    reader, index = _rawLog(tmp_path, [
        _stateChange("request_received", activity="chat", action="assembling"),
        _stateChange("invocation_prepared", activity="chat", action="executing"),
        _stateChange("invocation_finished", activity="chat", action="result_received"),
        _stateChange("chat_unknown", activity="chat", action="assembling"),
    ])
    work = reader.events(index, 10, workOnly=True)
    assert [item["trigger"] for item in work] == [
        "invocation_finished", "invocation_prepared", "request_received",
    ]
    assert [item["message"] for item in work] == [
        "已收到执行结果", "开始执行会话", "开始装配会话上下文",
    ]
    assert all(item["activity"] == "chat" for item in work)


def test_run_finished_success_message_uses_real_activity(tmp_path):
    cases = [
        ("chat", "会话已完成", "20260105T000000.001Z"),
        ("answer_question", "回答已完成", "20260105T000000.002Z"),
        ("edit_facts", "更新完成", "20260105T000000.003Z"),
    ]
    for activity, expected, name in cases:
        reader, index = _rawLog(
            tmp_path,
            [_finished("succeeded", activity=activity, action="result_received")],
            name=name,
        )
        work = reader.events(index, 10, workOnly=True)
        assert work[0]["message"] == expected


def test_run_finished_failed_closing_phases_are_distinct(tmp_path):
    cases = [
        ("preparing_commit", "准备提交失败", "20260105T000001.001Z"),
        ("committing_knowledge", "提交知识库失败", "20260105T000001.002Z"),
        ("confirming_commit", "确认版本失败", "20260105T000001.003Z"),
    ]
    for phase, expected, name in cases:
        reader, index = _rawLog(
            tmp_path,
            [_finished("failed", activity="edit_facts", action="edit_description", phase=phase)],
            name=name,
        )
        work = reader.events(index, 10, workOnly=True)
        assert work[0]["message"] == expected


def test_relative_paths_keep_their_spelling_for_display_and_log_reads(tmp_path):
    values = Config.defaults()
    values["paths"].update({
        "library": "library",
        "logs": "logs",
        "state": str(tmp_path / "state.json"),
    })
    config = Config(tmp_path / "config.json", values)
    binding = ConfigBinding(config.configFile, config, None, ("test",))

    assert binding.source()["library"] == "library"
    assert binding.libraryPath == Path("library")
    assert binding.resolvedLibraryPath == (Path.cwd() / "library").resolve()
    assert binding.resolveLogFile("logs/run.log") == Path("logs/run.log")
