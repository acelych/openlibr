from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

from libview.runs import loadConfig
from libview.system import SystemProbe
from .conftest import writeConfig


pytestmark = pytest.mark.integration


def _state(path: Path, *, pid: int, status: str = "running", updated: str | None = None) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    value = {
        "schemaVersion": 1,
        "runId": "run-liveness",
        "pid": pid,
        "operation": "add",
        "status": status,
        "activity": "question_experiences",
        "action": "judge_current",
        "startedAt": now,
        "updatedAt": updated or now,
        "logFile": "logs/test.log",
        "revision": 1,
        "current": None,
        "progress": {},
        "reason": None,
        "checkpoint": None,
    }
    path.write_text(json.dumps(value), encoding="utf-8")
    return value


def test_no_state_and_no_lock_is_stopped(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    probe = SystemProbe()
    result = probe.observeOwner(config.getPath("state"), None, binding)
    assert result["status"] == "stopped"
    assert result["lockHeld"] is False
    assert result["pid"] is None


def test_stale_pid_without_lock_is_stopped(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    statePath = config.getPath("state")
    statePath.write_text(json.dumps({
        "schemaVersion": 1, "runId": "run-stale", "pid": 999999,
        "operation": "add", "status": "running",
        "activity": "question_experiences", "action": "judge_current",
        "startedAt": "2020-01-01T00:00:00.000Z",
        "updatedAt": "2020-01-01T00:00:00.000Z",
        "logFile": "logs/stale.log", "revision": 1, "current": None,
        "progress": {}, "reason": None, "checkpoint": None,
    }), encoding="utf-8")
    from openlibr.logging import RunLog
    snapshot = RunLog.readSnapshot(statePath)
    result = SystemProbe().observeOwner(statePath, snapshot, binding)
    assert result["status"] == "stopped"
    assert result["lockHeld"] is False
    assert result["pid"] is None


def test_lock_owner_without_state_is_unknown(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    lockPath = config.getPath("state").with_name(".state.json.lock")
    code = (
        "import fcntl, os, sys, time;"
        "fd=os.open(sys.argv[1], os.O_CREAT|os.O_RDWR, 0o600);"
        "fcntl.flock(fd, fcntl.LOCK_EX);"
        "print('ready', flush=True);"
        "time.sleep(30)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(lockPath), str(config.configFile)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "ready"
        result = SystemProbe().observeOwner(
            config.getPath("state"), None, binding,
        )
        assert result["status"] == "unknown"
        assert result["lockHeld"] is True
        assert result["pid"] == child.pid
        assert "can be associated" in result["evidence"]
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_matching_lock_owner_and_state_is_running(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    binding = loadConfig(config.configFile)
    lockPath = config.getPath("state").with_name(".state.json.lock")
    code = (
        "import fcntl, os, sys, time;"
        "fd=os.open(sys.argv[1], os.O_CREAT|os.O_RDWR, 0o600);"
        "fcntl.flock(fd, fcntl.LOCK_EX);"
        "print('ready', flush=True);"
        "time.sleep(30)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(lockPath), str(config.configFile)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "ready"
        _state(config.getPath("state"), pid=child.pid)
        from openlibr.logging import RunLog
        snapshot = RunLog.readSnapshot(config.getPath("state"))
        result = SystemProbe().observeOwner(config.getPath("state"), snapshot, binding)
        assert result["status"] == "running"
        assert result["pid"] == child.pid
        assert result["lockHeld"] is True
        assert str(config.configFile) not in result["evidence"]
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_interface_sampling_has_rates_after_two_samples(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    config = writeConfig(tmp_path, library)
    probe = SystemProbe()
    liveness = {
        "status": "stopped", "pid": None,
        "evidence": "no run", "lockHeld": False,
    }
    first = probe.observeConnections(liveness, config.getPath("state"))
    second = probe.observeConnections(liveness, config.getPath("state"))
    assert first["status"] == "idle"
    assert second["status"] == "idle"
    assert len(second["interfaces"]) == len(first["interfaces"])
    if second["interfaces"]:
        assert second["interfaces"][0]["rxBytes"] >= 0
        assert second["interfaces"][0]["rxRate"] is None or second["interfaces"][0]["rxRate"] >= 0
    assert "host-wide" in second["note"]
    assert "provider HTTP" in second["note"]
