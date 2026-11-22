from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

from openlibr.config import Config
from openlibr.logging import RunLog
from openlibr.storage.library import KnowledgeLibrary


@pytest.fixture(autouse=True)
def isolatedWorkingDirectory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def writeConfig(tmp_path: Path, library: Path, *, state: str = "state.json", logs: str = "logs") -> Config:
    path = tmp_path / "config.json"
    values = Config.defaults()
    statePath = Path(state)
    logsPath = Path(logs)
    values["paths"].update({
        "library": str(library),
        "state": str(statePath if statePath.is_absolute() else tmp_path / statePath),
        "logs": str(logsPath if logsPath.is_absolute() else tmp_path / logsPath),
    })
    config = Config(path, values)
    config.save()
    return config


def writeLibrary(library: Path, contents: dict[str, str]) -> None:
    library.mkdir(parents=True, exist_ok=True)
    for name, value in contents.items():
        (library / name).write_text(value, encoding="utf-8", newline="")


def buildContents() -> tuple[dict[str, str], dict[str, str], str, str]:
    library = KnowledgeLibrary(Path("/nonexistent/libview-seed"))
    tag = library.graph.createTag("alpha")
    builder = library.graph.createExperienceBuilder()
    factual = builder.createFactual(
        None,
        {
            "environment": ["sandbox"],
            "background": "background",
            "process": "process",
            "results": [["result", [{"source": "note.txt", "content": "evidence"}]]],
        },
        {
            "title": "fact one",
            "cue": "cue",
            "conclusion": "conclusion",
            "tagAsso": [{"tag": "alpha", "relation": "Primary", "reason": "reason"}],
        },
    )
    derived = builder.createDerived(
        None,
        {
            "title": "derived one",
            "cue": "cue",
            "conclusion": "conclusion",
            "desc": "description",
            "tagAsso": [{"tag": "alpha", "relation": "Related", "reason": "reason"}],
        },
    )
    before = library.serialize()
    library.graph.renameTag(tag.id, "beta")
    after = library.serialize()
    return before, after, tag.id, factual.id + "," + derived.id


def makeCheckpoint(
    tmp_path: Path, config: Config, knowledge: dict[str, str], base: dict[str, str] | None,
    *, pending=None, schemaVersion: int = 1, libraryRoot: str | None = None,
) -> dict:
    if libraryRoot is None:
        configuredLibrary = config.getPath("library")
        libraryRoot = (
            None if configuredLibrary is None
            else str(Path(configuredLibrary).expanduser().resolve())
        )
    checkpoint = {
        "schemaVersion": schemaVersion,
        "key": "libview-test",
        "libraryRoot": libraryRoot,
        "request": {"operation": "add", "text": None, "materials": [], "mergeIds": [], "question": None},
        "materialManifest": [],
        "baseVersion": None,
        "baseKnowledge": base,
        "knowledge": knowledge,
        "controller": {},
        "pending": pending,
        "finalize": None,
        "commit": None,
    }
    run = RunLog.open(config, "add", checkpointKey="libview-test")
    with run:
        run.setCheckpoint(checkpoint)
        run.publish(
            "running",
            activity="question_experiences",
            action="judge_current",
            current={
                "itemId": "exp-test",
                "invocationId": "invocation-test",
                "processingStage": "waiting_agent",
                "runtimeStatus": "running",
                "stateEnteredAt": "2026-01-01T00:00:01.000Z",
                "actionStartedAt": "2026-01-01T00:00:01.000Z",
                "itemStartedAt": "2026-01-01T00:00:01.000Z",
                "elapsed": {"state": 1.0, "action": 1.0, "item": 1.0},
                "complete": False,
                "itemConsumed": False,
            },
            progress={"markedTagCount": 0, "pendingFactCount": 0, "checkedFactCount": 0, "scopeIteration": 0},
            trigger="test_checkpoint",
        )
        run.finish("failed", reason={"code": "fixture"})
    return checkpoint


def makeLog(logs: Path, runId: str = "run-replay") -> Path:
    logs.mkdir(parents=True, exist_ok=True)
    transitions = [
        ("initializing", None, None),
        ("running", "initialize_experience", "prepare_input"),
        ("running", "initialize_experience", "tag_fact"),
        ("running", "question_experiences", "judge_current"),
        ("running", "reorganize_prior", "reorganize_tags"),
        ("running", "reorganize_prior", "edit_derived"),
        ("running", "retag_experiences", "tag_derived"),
        ("running", "retag_experiences", "tag_facts"),
        ("running", "edit_facts", "edit_description"),
        ("finalizing", "edit_facts", "edit_description"),
        ("succeeded", "edit_facts", "edit_description"),
    ]
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    records = []
    for index, (status, activity, action) in enumerate(transitions, start=1):
        timestamp = (start + timedelta(seconds=index)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        event = "run_started" if index == 1 else "run_finished" if status == "succeeded" else "state_changed"
        previous = transitions[index - 2] if index > 1 else (None, None, None)
        trigger = "fixture"
        if (
            status == "running"
            and activity in {"initialize_experience", "question_experiences", "reorganize_prior", "retag_experiences", "edit_facts"}
            and previous[1] in {"initialize_experience", "question_experiences", "reorganize_prior", "retag_experiences", "edit_facts"}
            and previous[1] != activity
        ):
            trigger = "state_advanced"
        elif status == "finalizing" and activity == "edit_facts":
            trigger = "agent_state_finished"
        current = None
        if trigger == "agent_state_finished":
            current = {
                "invocationId": "invocation-replay",
                "complete": True,
                "runtimeStatus": "succeeded",
            }
        data = {
            "from": {"status": previous[0], "activity": previous[1], "action": previous[2]},
            "to": {"status": status, "activity": activity, "action": action},
            "trigger": trigger,
            "revision": index,
            "current": current,
            "progress": {"checkedFactCount": 1},
            "reason": None,
        }
        records.append({
            "timestamp": timestamp,
            "level": "INFO",
            "owner": "openlibr.logging",
            "message": "Run state published",
            "event": event,
            "runId": runId,
            "invocationId": "invocation-replay",
            "seq": index,
            "data": data,
        })
    path = logs / "20260101T000000.000000Z.log"
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )
    return path


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    command = [
        "git", "-C", str(root),
        "-c", "user.name=LibView Test",
        "-c", "user.email=libview@example.invalid",
        *args,
    ]
    return subprocess.run(command, capture_output=True, text=True, env=environment, check=True)


def initLibraryGit(library: Path) -> None:
    git(library, "init", "--quiet")
    git(library, "add", "--", "tag.jsonl", "fact.jsonl", "deriv.jsonl")
    git(library, "commit", "--quiet", "-m", "first")


def fileHashes(root: Path) -> dict[str, str]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.name.endswith(".lock"):
            result[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result
