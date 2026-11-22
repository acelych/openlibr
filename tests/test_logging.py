"""Run records: lifecycle, atomic snapshots, isolation and storage failures."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import stat
import subprocess
import sys
from threading import Event, Thread

import pytest

from openlibr import Config
from openlibr.logging import RunAlreadyActive, RunCheckpointConflict, RunLog, RunLogError


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def runFromTemporaryDirectory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def records(run):
    return [json.loads(line) for line in run.log_file.read_text().splitlines()]


def test_run_records_follow_the_working_directory_and_finish_after_scope_exit(tmp_path):
    config = Config.load(tmp_path / "settings" / "config.json")
    config.update({"paths": {"logs": "records", "state": "live/current.json"}})
    assert not config.getPath("logs").exists()
    root_handlers = list(logging.getLogger().handlers)
    with RunLog.open(config, "organize") as run:
        assert run.state["status"] == "initializing"
        assert run.log_file.parent == Path("records")
        assert run.state_file == Path("live/current.json")
        assert (tmp_path / "records" / run.log_file.name).is_file()
        assert (tmp_path / "live" / "current.json").is_file()
        assert stat.S_IMODE(run.log_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(run.state_file.stat().st_mode) == 0o600
        run.publish("running", activity="question_fact", action="executing", trigger="fact_selected",
                    current={"factId": "F-1", "invocationId": "I-1", "submitted": False},
                    progress={"checkedFactCount": 0})
        exported = run.state
        exported["current"]["factId"] = "not-the-original"
        assert run.state["current"]["factId"] == "F-1"
        snapshot = json.loads(run.state_file.read_text())
        event = records(run)[snapshot["lastEventSeq"] - 1]
        assert event["data"]["revision"] == snapshot["revision"]
        assert event["data"]["to"]["activity"] == "question_fact"
        assert event["data"]["current"] == snapshot["current"]
        run.finish("succeeded")
        assert json.loads(run.state_file.read_text())["status"] == "finalizing"
    assert not run.state_file.exists()
    assert run.state["status"] == "succeeded"
    assert records(run)[-1]["event"] == "run_finished"
    assert records(run)[-1]["data"]["durationSeconds"] >= 0
    assert logging.getLogger().handlers == root_handlers
    with pytest.raises(ValueError, match="reused"):
        with run:
            pass


@pytest.mark.parametrize("outcome", ["succeeded", "incomplete", "failed", "cancelled"])
def test_all_controlled_outcomes_remove_state_and_keep_the_log(tmp_path, outcome):
    with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
        run.finish(outcome)
    assert not run.state_file.exists()
    assert run.log_file.exists()
    assert run.state["status"] == outcome


def test_exit_never_assumes_success_and_an_exception_overrides_requested_success(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "test") as unfinished:
        pass
    assert unfinished.state["status"] == "incomplete"
    assert unfinished.state["reason"]["code"] == "finish_not_requested"
    with pytest.raises(RuntimeError, match="private payload"):
        with RunLog.open(config, "test") as failed:
            failed.finish("succeeded")
            raise RuntimeError("private payload")
    assert failed.state["status"] == "failed"
    assert "private payload" not in failed.log_file.read_text()
    assert not failed.state_file.exists()
    with pytest.raises(KeyboardInterrupt):
        with RunLog.open(config, "test") as cancelled:
            raise KeyboardInterrupt()
    assert cancelled.state["status"] == "cancelled"


def test_logging_levels_module_ownership_and_explicit_thread_binding(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"logging": {"level": "ERROR"}})
    with RunLog.open(config, "test") as run:
        logger = run.logger("openlibr.test", invocationId="I-1")
        logger.info("filtered out")
        logger.error("first line\nsecond line", extra={"event": "test_error", "data": {"returncode": 7}})
        logger.exception("safe summary")
        run.publish("running", activity="read", trigger="request_ready")
        run.finish("succeeded")
    lines = records(run)
    assert "filtered out" not in run.log_file.read_text()
    diagnostic = next(line for line in lines if line["event"] == "test_error")
    assert diagnostic["owner"] == "openlibr.test"
    assert diagnostic["invocationId"] == "I-1"
    assert diagnostic["message"] == "first line\nsecond line"
    assert diagnostic["level"] == "ERROR"
    assert diagnostic["data"] == {"returncode": 7}
    assert {line["event"] for line in lines} >= {"run_started", "state_changed", "run_finished"}

    with RunLog.open(config, "parallel") as parallel:
        bound = parallel.logger("openlibr.worker", invocationId="thread-invocation")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda number: bound.error("worker %d", number), range(80)))
        parallel.finish("succeeded")
    lines = records(parallel)
    assert [line["seq"] for line in lines] == list(range(1, len(lines) + 1))
    assert len([line for line in lines if line["invocationId"] == "thread-invocation"]) == 80


def test_required_events_survive_error_level_while_ordinary_info_stays_filtered(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"logging": {"level": "ERROR"}})
    with RunLog.open(config, "test") as run:
        logger = run.logger("openlibr.worker")
        logger.info("ordinary diagnostic", extra={"event": "ordinary_info"})
        logger.info("business work", extra={
            "event": "workflow_work_completed", "data": {}, "required": True,
        })
        run.finish("succeeded")
    lines = records(run)
    assert any(line["event"] == "workflow_work_completed" for line in lines)
    assert not any(line["event"] == "ordinary_info" for line in lines)


def test_required_event_write_failure_stops_instead_of_reporting_success(tmp_path, capsys):
    class BrokenStream:
        def __init__(self, stream):
            self.stream = stream
        def write(self, text):
            raise OSError("private native output")
        def close(self):
            self.stream.close()
    with pytest.raises(RunLogError):
        with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
            run._stream = BrokenStream(run._stream)
            run.logger("openlibr.worker").info("business work", extra={
                "event": "workflow_work_completed", "data": {}, "required": True,
            })
    assert run.state["status"] != "succeeded"
    assert "private native output" not in capsys.readouterr().err


def test_invalid_transitions_and_payloads_never_publish_and_new_work_replaces_old(tmp_path):
    with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
        before = run.state
        with pytest.raises(ValueError, match="finish"):
            run.publish("succeeded", trigger="wrong")
        with pytest.raises(ValueError, match="JSON object"):
            run.publish("running", current=["not-an-object"], trigger="wrong")
        with pytest.raises(ValueError, match="counters"):
            run.publish("running", progress={"count": True}, trigger="wrong")
        assert run.state == before
        metadata = {"documentId": "D-1", "references": ["R-1"], "attributes": {"kind": "index"}}
        run.publish("running", current=metadata, trigger="document_selected")
        assert json.loads(run.state_file.read_text())["current"] == metadata
        run.publish("running", current={"invocationId": "old", "submitted": True, "complete": False},
                    trigger="receipt_received")
        run.publish("running", current={"invocationId": "new"}, trigger="work_selected")
        assert run.state["current"] == {"invocationId": "new"}
        run.finish("incomplete")
        with pytest.raises(ValueError, match="transition"):
            run.publish("running", trigger="too_late")


def test_finalizing_phases_update_metadata_but_never_return_to_running(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "add") as run:
        run.publish(
            "running", activity="edit_facts", action="edit_description",
            current={"processingStage": "waiting_agent"},
            progress={"checkedFactCount": 1}, trigger="waiting_agent",
        )
        for phase in ("preparing_commit", "committing_knowledge", "confirming_commit"):
            run.publish(
                "finalizing", activity="edit_facts", action="edit_description",
                current={"processingStage": phase},
                progress={"checkedFactCount": 1}, trigger=phase,
            )
            snapshot = RunLog.readSnapshot(run.state_file)
            assert snapshot["status"] == "finalizing"
            assert snapshot["activity"] == "edit_facts"
            assert snapshot["action"] == "edit_description"
            assert snapshot["current"] == {"processingStage": phase}
            assert snapshot["progress"] == {"checkedFactCount": 1}
        with pytest.raises(ValueError, match="transition"):
            run.publish("running", trigger="resume_business")
        run.finish("succeeded")
    assert not run.state_file.exists()
    assert run.state["status"] == "succeeded"


def test_atomic_snapshots_are_readable_during_publication(tmp_path):
    failures = []
    stop = Event()
    with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
        def read_snapshots():
            while not stop.is_set():
                try:
                    snapshot = json.loads(run.state_file.read_text())
                    assert snapshot["runId"] == run.run_id
                    assert isinstance(snapshot["revision"], int)
                except BaseException as error:
                    failures.append(error)
                    return
        reader = Thread(target=read_snapshots)
        reader.start()
        try:
            for count in range(30):
                run.publish("running", progress={"count": count}, trigger="progress_updated")
        finally:
            stop.set()
            reader.join(timeout=5)
        run.finish("succeeded")
    assert not reader.is_alive()
    assert not failures


def test_lock_excludes_another_process_without_touching_the_active_snapshot(tmp_path):
    config = Config.load(tmp_path / "config.json")
    script = """
import sys
from openlibr import Config
from openlibr.logging import RunLog, RunAlreadyActive
try:
    with RunLog.open(Config.load(sys.argv[1]), 'competitor'):
        pass
except RunAlreadyActive:
    sys.exit(23)
"""
    with RunLog.open(config, "owner") as run:
        before = run.state_file.read_bytes()
        child = subprocess.run([sys.executable, "-c", script, str(config.configFile)], capture_output=True)
        assert child.returncode == 23, child.stderr
        assert run.state_file.read_bytes() == before
        assert len(list(config.getPath("logs").glob("*.log"))) == 1
        with pytest.raises(RunAlreadyActive):
            with RunLog.open(config, "same-process-competitor"):
                pass
        run.finish("succeeded")
    with RunLog.open(config, "next") as next_run:
        next_run.finish("succeeded")


def test_crash_leaves_state_and_next_run_reports_only_safe_previous_metadata(tmp_path):
    config = Config.load(tmp_path / "config.json")
    script = """
import os, sys
from openlibr import Config
from openlibr.logging import RunLog
with RunLog.open(Config.load(sys.argv[1]), 'crash') as run:
    run.publish('running', activity='question_fact', trigger='fact_selected')
    os._exit(17)
"""
    child = subprocess.run([sys.executable, "-c", script, str(config.configFile)], capture_output=True)
    assert child.returncode == 17, child.stderr
    previous = json.loads(config.getPath("state").read_text())
    assert previous["status"] == "running"
    with RunLog.open(config, "next") as run:
        recovered = next(line for line in records(run) if line["event"] == "previous_state_found")
        assert recovered["data"]["runId"] == previous["runId"]
        assert run.state["runId"] != previous["runId"]
        assert run.state["activity"] is None
        run.finish("succeeded")


def test_state_write_failure_preserves_last_snapshot_releases_lock_and_stops_logging(tmp_path, monkeypatch, capsys):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(RunLogError, match="persist"):
        with RunLog.open(config, "test") as run:
            before = run.state_file.read_bytes()
            with monkeypatch.context() as patch:
                def fail(*args):
                    raise OSError("private storage details")
                patch.setattr(os, "replace", fail)
                run.publish("running", trigger="ready")
    assert run.state_file.read_bytes() == before
    assert run.state["status"] == "initializing"
    assert "private storage details" not in capsys.readouterr().err
    assert list(tmp_path.glob(".state.json.*")) == [tmp_path / ".state.json.lock"]
    with RunLog.open(config, "next") as next_run:
        next_run.finish("succeeded")


def test_log_write_failure_is_not_swallowed_or_retried_on_exit(tmp_path, capsys):
    class BrokenStream:
        def __init__(self, stream):
            self.stream = stream
        def write(self, text):
            raise OSError("private native output")
        def close(self):
            self.stream.close()
    with pytest.raises(RunLogError):
        with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
            before = run.state_file.read_bytes()
            run._stream = BrokenStream(run._stream)
            run.logger("openlibr.worker").error("safe message")
    assert run.state_file.read_bytes() == before
    assert "private native output" not in capsys.readouterr().err


def test_timestamp_collisions_never_overwrite_a_log(tmp_path, monkeypatch):
    from openlibr import logging as run_logging
    monkeypatch.setattr(run_logging, "_now", lambda: datetime(2026, 10, 28, tzinfo=timezone.utc))
    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "one") as first:
        first.finish("succeeded")
    original = first.log_file.read_bytes()
    with RunLog.open(config, "two") as second:
        second.finish("succeeded")
    assert first.log_file != second.log_file
    assert first.log_file.read_bytes() == original


def test_catching_a_storage_failure_cannot_turn_scope_exit_into_success(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(RunLogError, match="no longer writable"):
        with RunLog.open(config, "test") as run:
            with monkeypatch.context() as patch:
                def fail(*args):
                    raise OSError("write failed")
                patch.setattr(os, "replace", fail)
                with pytest.raises(RunLogError):
                    run.publish("running", trigger="ready")
    assert run.state_file.exists()
    assert run.state["status"] == "initializing"


def test_failed_initial_publication_releases_the_run_lock(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("initial write failed")
        patch.setattr(os, "replace", fail)
        with pytest.raises(RunLogError):
            with RunLog.open(config, "test"):
                pytest.fail("Initialization must not succeed")
    with RunLog.open(config, "next") as run:
        run.finish("succeeded")


def test_log_close_failure_does_not_mask_original_business_exception(tmp_path):
    class CloseFailure:
        def __init__(self, stream):
            self.stream = stream
        def __getattr__(self, name):
            return getattr(self.stream, name)
        def close(self):
            self.stream.close()
            raise OSError("close failed")
    original = RuntimeError("business failure")
    with pytest.raises(RuntimeError) as caught:
        with RunLog.open(Config.load(tmp_path / "config.json"), "test") as run:
            run._stream = CloseFailure(run._stream)
            raise original
    assert caught.value is original
    assert run.state_file.exists()


def test_workflow_checkpoint_is_inherited_under_lock_and_never_logged_as_data(tmp_path):
    from openlibr.logging import RunCheckpointConflict

    config = Config.load(tmp_path / "config.json")
    key = "add-request-key"
    checkpoint = {"key": key, "secretPayload": "must-not-enter-log", "schemaVersion": 1}
    with RunLog.open(config, "add", checkpointKey=key) as run:
        run.setCheckpoint(checkpoint)
        run.finish("failed")
    assert run.state_file.exists()
    snapshot = json.loads(run.state_file.read_text())
    assert snapshot["status"] == "failed"
    assert snapshot["checkpoint"] == checkpoint
    assert "must-not-enter-log" not in run.log_file.read_text()
    before = run.state_file.read_bytes()

    with pytest.raises(RunCheckpointConflict):
        with RunLog.open(config, "ask") as competitor:
            pass
    assert run.state_file.read_bytes() == before

    with pytest.raises(RunCheckpointConflict):
        with RunLog.open(config, "add", checkpointKey="another-request") as competitor:
            pass
    assert run.state_file.read_bytes() == before

    with RunLog.open(config, "add", checkpointKey=key) as retry:
        assert retry.previousCheckpoint == checkpoint
        assert retry.checkpoint == checkpoint
        retry.setCheckpoint({**checkpoint, "commit": {"committed": True}})
        retry.finish("succeeded")
    assert not retry.state_file.exists()


@pytest.mark.parametrize("outcome", ["incomplete", "failed", "cancelled"])
def test_workflow_checkpoint_survives_failed_controlled_exits(tmp_path, outcome):
    config = Config.load(tmp_path / "config.json")
    key = "update"
    with RunLog.open(config, "add", checkpointKey=key) as run:
        run.setCheckpoint({"key": key, "stage": "judging"})
        run.finish(outcome)
    assert run.state_file.exists()
    assert json.loads(run.state_file.read_text())["checkpoint"]["stage"] == "judging"


@pytest.mark.parametrize("payload", [
    b'{"runId": ',
    b"not-json",
    b"[]",
    b"\xff\xfe",
])
def test_damaged_or_nonobject_state_is_rejected_without_overwriting(tmp_path, payload):
    from openlibr.logging import RunCheckpointConflict

    config = Config.load(tmp_path / "config.json")
    state = config.getPath("state")
    state.write_bytes(payload)
    for operation in ("ask", "chat", "add"):
        with pytest.raises(RunCheckpointConflict, match="refusing to overwrite"):
            with RunLog.open(config, operation):
                pytest.fail("damaged state must not start a run")
        assert state.read_bytes() == payload


def test_valid_legacy_observation_without_checkpoint_still_starts_normally(tmp_path):
    config = Config.load(tmp_path / "config.json")
    state = config.getPath("state")
    state.write_text(json.dumps({"runId": "old", "status": "running"}))
    with RunLog.open(config, "chat") as run:
        assert run.previousCheckpoint is None
        run.finish("succeeded")
    assert not state.exists()


def test_externally_edited_checkpoint_with_valid_json_is_rejected_by_digest(tmp_path):
    from openlibr.logging import RunCheckpointConflict

    config = Config.load(tmp_path / "config.json")
    key = "checkpoint-digest"
    with RunLog.open(config, "add", checkpointKey=key) as run:
        run.setCheckpoint({"key": key, "controller": {"stateComplete": False}})
        run.finish("failed")
    state = run.state_file
    original = json.loads(state.read_text())
    assert isinstance(original["checkpointDigest"], str)
    original["checkpoint"]["controller"]["stateComplete"] = True
    state.write_text(json.dumps(original))
    damaged = state.read_bytes()

    with pytest.raises(RunCheckpointConflict, match="digest"):
        with RunLog.open(config, "add", checkpointKey=key):
            pytest.fail("edited checkpoint must not start")
    assert state.read_bytes() == damaged


def test_checkpoint_without_digest_is_rejected_but_plain_state_is_not(tmp_path):
    from openlibr.logging import RunCheckpointConflict

    config = Config.load(tmp_path / "config.json")
    state = config.getPath("state")
    state.write_text(json.dumps({
        "runId": "old", "status": "failed",
        "checkpoint": {"key": "k"},
    }))
    first = state.read_bytes()
    with pytest.raises(RunCheckpointConflict, match="digest"):
        with RunLog.open(config, "add", checkpointKey="k"):
            pytest.fail("checkpoint without digest must not start")
    assert state.read_bytes() == first

    state.write_text(json.dumps({"runId": "old", "status": "running"}))
    with RunLog.open(config, "chat") as run:
        run.finish("succeeded")
    assert not state.exists()


@pytest.mark.unit
def test_read_snapshot_missing_path_returns_none_without_creating_anything(tmp_path):
    path = tmp_path / "missing" / "state.json"
    assert RunLog.readSnapshot(path) is None
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


def test_read_snapshot_returns_published_checkpoint_while_run_lock_is_held(tmp_path):
    config = Config.load(tmp_path / "config.json")
    key = "read-snapshot"
    with RunLog.open(config, "add", checkpointKey=key) as run:
        run.setCheckpoint({"key": key, "schemaVersion": 1})
        snapshot = RunLog.readSnapshot(run.state_file)
        assert snapshot["schemaVersion"] == 1
        assert snapshot["runId"] == run.run_id
        assert snapshot["checkpoint"] == {"key": key, "schemaVersion": 1}
        assert snapshot["checkpointDigest"]
        run.finish("failed")
    assert RunLog.readSnapshot(run.state_file) == json.loads(
        run.state_file.read_text()
    )


@pytest.mark.unit
@pytest.mark.parametrize("payload,message", [
    (b'{"runId": ', "damaged"),
    (b"not-json", "damaged"),
    (b"[]", "not an object"),
    (b"\xff\xfe", "unreadable"),
    (b'{"runId":"old","status":"running"}', "schemaVersion"),
    (b'{"schemaVersion":true,"runId":"old"}', "version"),
    (b'{"schemaVersion":2,"runId":"old"}', "version"),
    (b'{"schemaVersion":1,"checkpoint":{"value":NaN}}', "damaged"),
    (b'{"schemaVersion":1,"checkpoint":{"value":Infinity}}', "damaged"),
    (b'{"schemaVersion":1,"progress":{"count":-Infinity}}', "damaged"),
])
def test_read_snapshot_rejects_damaged_or_unsupported_files(tmp_path, payload, message):
    from openlibr.logging import RunCheckpointConflict

    path = tmp_path / "state.json"
    path.write_bytes(payload)
    with pytest.raises(RunCheckpointConflict, match=message):
        RunLog.readSnapshot(path)
    assert path.read_bytes() == payload


@pytest.mark.unit
def test_read_snapshot_rejects_symlinks_and_non_regular_paths(tmp_path):
    from openlibr.logging import RunCheckpointConflict

    target = tmp_path / "target.json"
    target.write_text(json.dumps({"schemaVersion": 1}), encoding="utf-8")
    link = tmp_path / "state.json"
    link.symlink_to(target)
    with pytest.raises(RunCheckpointConflict, match="symlink"):
        RunLog.readSnapshot(link)

    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(RunCheckpointConflict, match="not a regular file"):
        RunLog.readSnapshot(directory)


def test_read_snapshot_rejects_bad_checkpoint_digest_without_writing(tmp_path):
    from openlibr.logging import RunCheckpointConflict

    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "add", checkpointKey="digest") as run:
        run.setCheckpoint({"key": "digest"})
        run.finish("failed")
    state = run.state_file
    damaged = json.loads(state.read_text())
    damaged["checkpoint"]["key"] = "tampered"
    state.write_text(json.dumps(damaged), encoding="utf-8")
    before = state.read_bytes()

    with pytest.raises(RunCheckpointConflict, match="digest"):
        RunLog.readSnapshot(state)
    assert state.read_bytes() == before


def test_maintenance_uses_the_real_state_lock_without_starting_a_run(tmp_path):
    config = Config.load(tmp_path / "config.json")
    stateFile = config.getPath("state")
    logs = config.getPath("logs")
    with RunLog.maintenance(config):
        assert not stateFile.exists()
        assert not logs.exists()
        with pytest.raises(RunAlreadyActive):
            with RunLog.open(config, "management"):
                pytest.fail("maintenance must exclude a real run")
    assert not stateFile.exists()
    assert not logs.exists()
    with RunLog.open(config, "after-maintenance") as run:
        assert run.state["status"] == "initializing"


def test_maintenance_rejects_a_retained_checkpoint_and_releases_the_lock(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with RunLog.open(config, "test", checkpointKey="request") as run:
        run.setCheckpoint({"key": "request"})
        run.finish("failed", reason={"code": "stopped"})
    stateFile = config.getPath("state")
    assert stateFile.exists()
    with pytest.raises(RunCheckpointConflict, match="checkpoint"):
        with RunLog.maintenance(config):
            pytest.fail("a retained checkpoint must block maintenance")
    stateFile.unlink()
    with RunLog.maintenance(config):
        pass


def test_maintenance_rejects_damaged_state_even_without_a_readable_checkpoint(tmp_path):
    config = Config.load(tmp_path / "config.json")
    stateFile = config.getPath("state")
    stateFile.write_text("not JSON", encoding="utf-8")
    with pytest.raises(RunCheckpointConflict, match="damaged"):
        with RunLog.maintenance(config):
            pytest.fail("damaged state must fail closed")


def test_maintenance_allows_a_legacy_observation_without_a_checkpoint(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.getPath("state").write_text(
        json.dumps({"runId": "old", "status": "succeeded"}), encoding="utf-8",
    )
    with RunLog.maintenance(config):
        pass
