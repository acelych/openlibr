"""Live real-model end-to-end test for the upstream ``openlibr.agent`` package.

The test only imports ``openlibr.agent``. It never imports OpenLibr Config,
workflow, CLI, prompts, core or storage, and it runs OpenCode 1.19.4 against the
cannbot provider endpoint inside the exec sandbox.

Run explicitly with::

    OPENLIBR_LIVE=1 python -m pytest tests_e2e/agent_live -q -s
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Iterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from support import (  # noqa: E402
    assertCleanImport,
    assertLastAssistant,
    assertPytestToolEvidence,
    describeEvents,
    preflight,
    pythonResources,
    runRound,
    sha256,
    snapshotHome,
    stageCredentials,
    treeChanges,
    treeDigest,
)

from openlibr.agent import (  # noqa: E402
    Agent,
    AgentConfigBuilder,
    EnvironmentPolicy,
    HarnessConfig,
    ModelSpec,
    PathBinding,
)
from openlibr.agent.harness.entry import OpenCodeHarness  # noqa: E402


pytestmark = [pytest.mark.e2e, pytest.mark.real_model]

MODEL = "cannbot/DeepSeek-V4.1-Flash"
REPO = Path(__file__).resolve().parents[2]


def _writeProject(project: Path) -> dict[str, str]:
    project.mkdir(parents=True)
    (project / "calc.py").write_text(
        "def add(left, right):\n    return left - right\n", encoding="utf-8",
    )
    (project / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n"
        "    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    (project / "AGENTS.md").write_text(
        "Run `python -m pytest -q` to verify the project.\n"
        "Fix only the implementation in calc.py. Never modify test_calc.py.\n",
        encoding="utf-8",
    )
    return {
        name: sha256(project / name)
        for name in ("calc.py", "test_calc.py")
    }


def _writeConfig(root: Path, model: str, plugin: Path) -> Path:
    config = root / "opencode.json"
    config.write_text(
        json.dumps({
            "$schema": "https://opencode.ai/config.json",
            "model": model,
            "small_model": model,
            "plugin": [plugin.as_uri()],
            "permission": "allow",
            "snapshot": False,
            "autoupdate": False,
            "compaction": {"auto": False},
        }, indent=2) + "\n",
        encoding="utf-8",
    )
    return config


def _hostPytest(project: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-I", "-m", "pytest", "-q"],
        cwd=project, capture_output=True, text=True, timeout=120,
    )


def _sessionRow(database: Path, sessionId: str):
    connection = sqlite3.connect(str(database))
    try:
        return connection.execute(
            "select id, parent_id, model from session where id = ?",
            (sessionId,),
        ).fetchall()
    finally:
        connection.close()


@pytest.fixture
def liveCredentials() -> Iterator[tuple[dict[str, Path], dict[str, Path]]]:
    resources = preflight()
    with tempfile.TemporaryDirectory(
        prefix="openlibr-live-credentials-",
    ) as directory:
        staged = stageCredentials(resources, Path(directory))
        yield resources, staged


def test_agent_opencode_live_project_repair(tmp_path, liveCredentials):
    resources, staged = liveCredentials
    assertCleanImport(REPO)
    provider, modelId = MODEL.split("/", 1)
    modelId = modelId.split("#", 1)[0]
    openLibrHome = Path.home() / ".config" / "openlibr"
    homeBefore = snapshotHome(openLibrHome)

    authBefore = sha256(staged["auth"])
    sessionBefore = sha256(staged["session"])
    root = tmp_path / "live"
    root.mkdir()
    project = root / "project"
    initial = _writeProject(project)
    config = _writeConfig(root, MODEL, resources["plugin"])
    database = root / "state" / "opencode.db"

    initialRun = subprocess.run(
        [sys.executable, "-I", "-m", "pytest", "-q", "--tb=short"],
        cwd=project, capture_output=True, text=True, timeout=120,
    )
    assert initialRun.returncode == 1, (
        f"initial pytest should fail rc=1, got rc={initialRun.returncode}\n"
        f"stdout={initialRun.stdout[-2000:]}\nstderr={initialRun.stderr[-2000:]}"
    )
    assert "1 failed" in initialRun.stdout, (
        f"initial pytest did not report 1 failed; rc={initialRun.returncode}\n"
        f"stdout={initialRun.stdout[-2000:]}\nstderr={initialRun.stderr[-2000:]}"
    )
    initialTree = treeDigest(project)

    policy = EnvironmentPolicy(
        mode="sandbox",
        backend_executable="bwrap",
        temp_root=root / "runs",
        artifact_directory=root / "artifacts",
        workspace_access="read-write",
        read_only_paths=(
            resources["plugin"],
            resources["nodeModules"],
            resources["package"],
            resources["lock"],
            *pythonResources(),
        ),
        bindings=(
            PathBinding(
                staged["auth"],
                "${HOME}/.local/share/opencode/auth.json",
                writable=False,
            ),
            PathBinding(
                staged["session"],
                "${HOME}/.local/share/opencode/session.json",
                writable=False,
            ),
        ),
        inherit_environment=(
            "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
        ),
    )
    builder = (
        AgentConfigBuilder()
        .paths.workspace(project)
        .paths.adapter(root / "adapter")
        .harness(HarnessConfig(OpenCodeHarness, {
            "database": str(database),
            "promptMode": "append",
            "agent": "build",
            "permissions": "allow",
        }, config_file=config))
        .exec.policy(policy)
        .model(ModelSpec(provider, modelId))
    )
    agent = Agent(builder)
    assert agent.model() == ModelSpec(provider, modelId)
    context = agent.newContext(project)

    nonce = f"LIVE-TOKEN-{uuid.uuid4().hex}"
    result1, events1 = runRound(
        agent, context,
        "Run the tests and report the exact failure. Do not modify files. "
        f"Remember this token for a later message: {nonce}",
    )
    assert result1.status == "succeeded", (
        f"round 1 status={result1.status} error={result1.error!r} "
        f"events={describeEvents(events1)}"
    )
    assert result1.text.strip(), (
        f"round 1 produced no text; events={describeEvents(events1)}"
    )
    assertLastAssistant(context.toDocument(), result1.text, "round 1")
    assertPytestToolEvidence(events1, "1 failed", "round 1")
    tree1 = treeDigest(project)
    assert treeChanges(initialTree, tree1) == [], (
        f"round 1 changed the project tree: "
        f"{treeChanges(initialTree, tree1)}; project={project}"
    )
    assert sha256(project / "test_calc.py") == initial["test_calc.py"], (
        f"round 1 modified test_calc.py; project={project}"
    )
    assert sha256(project / "calc.py") == initial["calc.py"], (
        f"round 1 modified calc.py; project={project}"
    )
    assert "left - right" in (project / "calc.py").read_text(encoding="utf-8")
    assert context.productSessionID is not None
    assert context.productSessionID.startswith("ses_"), (
        f"round 1 session={context.productSessionID!r}"
    )

    result2, events2 = runRound(
        agent, context,
        "Fix the implementation without changing tests, then run tests.",
    )
    assert result2.status == "succeeded", (
        f"round 2 status={result2.status} error={result2.error!r} "
        f"events={describeEvents(events2)}"
    )
    assert result2.complete is True
    assertLastAssistant(context.toDocument(), result2.text, "round 2")
    assertPytestToolEvidence(events2, "1 passed", "round 2")
    artifacts = result2.artifacts
    assert "database" in artifacts, f"round 2 artifacts={artifacts!r}"
    databaseArtifact = Path(artifacts["database"])
    assert databaseArtifact.is_file() and not databaseArtifact.is_symlink(), (
        f"round 2 database artifact is not a regular file: {databaseArtifact}"
    )
    assert sha256(project / "test_calc.py") == initial["test_calc.py"], (
        f"round 2 modified test_calc.py; project={project}"
    )
    assert sha256(project / "calc.py") != initial["calc.py"], (
        f"round 2 did not change calc.py; project={project} "
        f"events={describeEvents(events2)}"
    )
    tree2 = treeDigest(project)
    assert treeChanges(tree1, tree2) == ["calc.py"], (
        f"round 2 changed more than calc.py: "
        f"{treeChanges(tree1, tree2)}; project={project}"
    )

    host = _hostPytest(project)
    assert host.returncode == 0, (
        f"host pytest failed rc={host.returncode} project={project}\n"
        f"stdout={host.stdout[-2000:]}\nstderr={host.stderr[-2000:]}"
    )
    assert "1 passed" in host.stdout, (
        f"host pytest did not report 1 passed; project={project}\n"
        f"stdout={host.stdout[-2000:]}"
    )
    assert "skipped" not in host.stdout.lower(), (
        f"host pytest reported a skip; project={project}\n"
        f"stdout={host.stdout[-2000:]}"
    )

    savedSession = context.productSessionID
    agent.saveContext(context)
    loaded = agent.loadContext(context.id)
    assert loaded.productSessionID == savedSession
    assert loaded.revision == context.revision
    assert loaded.toDocument()["body"] == context.toDocument()["body"]
    sessionAfterLoad = loaded.productSessionID

    result3, events3 = runRound(
        agent, loaded,
        "Return only the token I asked you to remember from my first message.",
    )
    assert result3.status == "succeeded", (
        f"round 3 status={result3.status} error={result3.error!r} "
        f"events={describeEvents(events3)}"
    )
    assert result3.text.strip() == nonce, (
        f"round 3 did not return the first-message token; "
        f"text={result3.text!r} expected={nonce!r}"
    )
    assertLastAssistant(loaded.toDocument(), result3.text, "round 3")
    assert loaded.productSessionID == savedSession, (
        f"round 3 changed the session id: {loaded.productSessionID!r} "
        f"expected={savedSession!r}"
    )
    assert sessionAfterLoad == savedSession
    tree3 = treeDigest(project)
    assert treeChanges(tree2, tree3) == [], (
        f"round 3 changed the project tree: "
        f"{treeChanges(tree2, tree3)}; project={project}"
    )

    assert database.is_file(), f"temporary OpenCode database missing: {database}"
    rows = _sessionRow(database, savedSession)
    assert len(rows) == 1, (
        f"expected exactly one session row for {savedSession!r}; rows={rows!r}"
    )
    sessionId, parentId, rawModel = rows[0]
    assert sessionId == savedSession
    assert parentId is None, (
        f"session {savedSession!r} has parent_id={parentId!r}"
    )
    assert isinstance(rawModel, str) and rawModel, (
        f"session {savedSession!r} has no model JSON: {rawModel!r}"
    )
    model = json.loads(rawModel)
    assert model.get("providerID") == provider and model.get("id") == modelId, (
        f"session model={model!r} expected provider={provider!r} "
        f"id={modelId!r}"
    )

    roles = [
        entry["role"]
        for entry in loaded.toDocument()["body"]["entries"]
    ]
    assert roles == ["user", "assistant"] * 3, (
        f"context roles={roles}; expected one user/assistant pair per round; "
        f"session={loaded.productSessionID!r} project={project} "
        f"events={describeEvents(events1 + events2 + events3)}"
    )

    assert snapshotHome(openLibrHome) == homeBefore, (
        "the live run changed ~/.config/openlibr"
    )
    assert staged["auth"].is_file(), "staged auth.json disappeared during the run"
    assert sha256(staged["auth"]) == authBefore, (
        "the read-only auth snapshot was written during the run"
    )
    assert staged["session"].is_file(), (
        "staged session.json disappeared during the run"
    )
    assert sha256(staged["session"]) == sessionBefore, (
        "the read-only session snapshot was written during the run"
    )
    for name in ("state.json", "config.json", "logs"):
        assert not (project / name).exists(), (
            f"OpenLibr artifact {name!r} appeared inside the workspace"
        )
