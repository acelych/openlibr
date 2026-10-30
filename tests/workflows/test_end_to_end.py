"""End-to-end workflow through main, loopback CLI, controller and storage."""

from pathlib import Path
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from openlibr import Config
from openlibr.cli.main import main
from openlibr.cli.workflows import runAdd
from openlibr.workflows.controller import WorkflowController, WorkflowRequest
from openlibr.workflows.runner import WorkflowRunner


ROOT = Path(__file__).resolve().parents[2]


class CliDrivingExecutor:
    """A fake Agent that uses the same task/seek CLI a real harness would."""

    def __init__(self) -> None:
        self.calls = 0
        self.invocations = []

    def run(self, invocation, *, onEvent=None):
        self.calls += 1
        self.invocations.append(invocation)
        assert "loopback" in invocation.requiredCapabilities
        environment = {**os.environ, **invocation.environment, "PYTHONPATH": str(ROOT)}
        while True:
            fetched = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--get"],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert fetched.returncode == 0, fetched.stderr
            text = fetched.stdout
            if "当前状态工作完成" in text or "任务完成" in text:
                return SimpleNamespace(status="succeeded", submitted=False, complete=True)
            action = yaml.safe_load(text)["任务"]["action"]
            payload = self._payload(action)
            submitted = subprocess.run(
                [sys.executable, "-m", "openlibr", "task", "--set", json.dumps(payload)],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            assert submitted.returncode == 0, (action, submitted.stderr, submitted.stdout)

    @staticmethod
    def _payload(action):
        if action == "prepare_input":
            return {"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": ["e"], "background": "b", "process": "p",
                          "results": [["observed", [{"source": "log", "content": "text"}]]]},
            }]}
        if action == "tag_fact":
            return {"expId": "factual-1", "connect": [
                {"tag": "a", "relation": "Association", "reason": "r"}
            ]}
        if action == "judge_current":
            return {"questionTags": []}
        if action == "reorganize_tags":
            return {"noChange": True}
        if action == "edit_derived":
            return {"create": [{"title": "D", "cue": "DC", "conclusion": "cond", "desc": "body"}]}
        if action in {"tag_derived", "tag_facts"}:
            return {"changes": []}
        if action == "edit_description":
            return {"changes": []}
        if action == "compose_answer":
            return {"abstract": "The fact applies under its recorded condition.",
                    "reference": [{"id": "factual-1", "title": "T", "cue": "C"}]}
        raise AssertionError(f"Unexpected action: {action}")


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}, "executionEnvironment": {"mode": "sandbox"}})
    config.save()
    return config


def test_add_then_ask_through_main_and_loopback_cli(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    executor = CliDrivingExecutor()
    monkeypatch.setattr("openlibr.bootstrap.createExecutor", lambda *args, **kwargs: executor)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    added = yaml.safe_load(capsys.readouterr().out)
    assert added["status"] == "succeeded"
    assert executor.calls == 5
    library = config.getPath("library")
    assert (library / "fact.jsonl").is_file() and (library / "deriv.jsonl").is_file()

    assert main(["--config", str(config.configFile), "ask", "what applies?"]) == 0
    answer = yaml.safe_load(capsys.readouterr().out)
    assert answer == {
        "abstract": "The fact applies under its recorded condition.",
        "reference": [{"id": "factual-1", "title": "T", "cue": "C"}],
    }
    assert not config.getPath("state").exists()


def test_agent_that_exits_before_state_completion_does_not_advance(tmp_path):
    from openlibr.harness import HarnessRuntime
    from openlibr.harness.exec import EnvironmentPolicy, ExecutionEnvironment
    from openlibr.storage.library import KnowledgeLibrary

    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("add", text="raw"))
    manager = ExecutionEnvironment(EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts"
    ))

    class EarlyExit(HarnessRuntime):
        def __init__(self):
            super().__init__(manager, features={"alwaysOn"})

        def _executeNative(self):
            first = self.controller.task()
            self.controller.submit({"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": [], "background": "", "process": "", "results": []},
            }]}, first.taskId)
            # Return normally without submitting tag_fact.

    executor = SimpleNamespace()
    instance = EarlyExit()
    instance.controller = controller

    def run(invocation, onEvent=None):
        instance.run(invocation.id, "", invocation.contextPlan.startupMessage.content)
        return SimpleNamespace(status=instance.status, submitted=False, complete=False)

    executor.run = run
    result = WorkflowRunner(controller).run(executor)
    assert result.status == "incomplete"
    assert controller.activity == "initialize_experience"
    assert controller.action == "tag_fact"
    assert controller.task() is not None
    assert not controller.stateComplete


def test_material_directory_cannot_enclose_or_live_inside_the_library(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    library = config.getPath("library")
    inside = library / "notes"
    inside.mkdir(parents=True)

    def must_not_build(*args, **kwargs):
        raise AssertionError("Executor must not be built when a material overlaps the library")

    monkeypatch.setattr("openlibr.bootstrap.createExecutor", must_not_build)
    assert main(["--config", str(config.configFile), "add", "raw", "--dir", str(tmp_path)]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err
    assert main(["--config", str(config.configFile), "add", "raw", "--dir", str(inside)]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err


@pytest.mark.parametrize("section", [
    {"executionEnvironment": {"readOnlyPaths": ["library"]}},
    {"executionEnvironment": {"writablePaths": ["library"]}},
    {"executionEnvironment": {"bindings": [{"source": "library"}]}},
    {"executionEnvironment": {"runtimePaths": ["."]}},
    {"paths": {"state": "library/state.json"}},
    {"paths": {"opencodeDatabase": "library/sessions.db"}},
    {"paths": {"temporary": "library/tmp"}},
    {"paths": {"artifacts": "library/artifacts"}},
])
def test_workflow_rejects_mounts_or_resource_paths_overlapping_the_library(tmp_path, section):
    config = configured(tmp_path)
    config.update(section)
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("library_exists", [False, True])
def test_workflow_preflight_rejects_temporary_before_creating_it(tmp_path, library_exists):
    config = configured(tmp_path)
    library = config.getPath("library")
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("", encoding="utf-8")
        before = {path.relative_to(library) for path in library.rglob("*")}
    config.update({"paths": {"temporary": "library/new"}})
    config.save()
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
        assert not (library / "new").exists()
    else:
        assert not library.exists()


def test_workflow_rejects_binding_targets_that_cover_the_library(tmp_path):
    config = configured(tmp_path)
    (tmp_path / "outside").mkdir()
    config.update({"executionEnvironment": {"bindings": [{
        "source": "outside", "target": str(config.getPath("library")),
    }]}})
    with pytest.raises(ValueError, match="binding target must not overlap"):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("target,message", [
    ("relative/target", "Binding target must be absolute"),
    ("/tmp/../escape", "Binding target must be absolute"),
    ("${UNKNOWN}/target", "Unsupported binding target placeholder"),
])
def test_workflow_rejects_binding_targets_exec_does_not_allow(tmp_path, target, message):
    config = configured(tmp_path)
    (tmp_path / "outside").mkdir()
    config.update({"executionEnvironment": {"bindings": [{
        "source": "outside", "target": target,
    }]}})
    with pytest.raises(ValueError, match=message):
        runAdd(config, WorkflowRequest("add", text="raw"), None)


@pytest.mark.parametrize("section", [
    {"executionEnvironment": {"writablePaths": ["materials/writable"]}},
    {"executionEnvironment": {"bindings": [{
        "source": "materials/writable", "writable": True,
    }]}},
])
def test_workflow_rejects_writable_resources_overlapping_material(tmp_path, section):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    config.update(section)
    with pytest.raises(ValueError, match="must not overlap material directory"):
        runAdd(
            config, WorkflowRequest("add", text="raw", materials=(str(materials),)), None,
        )


def test_workflow_rejects_temporary_directory_inside_material(tmp_path):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    config.update({"paths": {"temporary": "materials/tmp"}})
    with pytest.raises(
        ValueError, match="Temporary directory must not be inside material directory",
    ):
        runAdd(
            config, WorkflowRequest("add", text="raw", materials=(str(materials),)), None,
        )
    assert not (materials / "tmp").exists()


def test_material_below_temporary_root_can_be_sibling_of_private_work(tmp_path, monkeypatch):
    config = configured(tmp_path)
    config.update({"paths": {"temporary": "scratch"}})
    materials = tmp_path / "scratch" / "materials"
    materials.mkdir(parents=True)

    class StoppedExecutor:
        def run(self, invocation, onEvent=None):
            return SimpleNamespace(status="failed", submitted=False, complete=False)

    monkeypatch.setattr(
        "openlibr.bootstrap.createExecutor", lambda *args, **kwargs: StoppedExecutor(),
    )
    result = runAdd(
        config, WorkflowRequest("add", text="raw", materials=(str(materials),)), None,
    )
    assert result.status == "failed"


@pytest.mark.parametrize("library_exists", [False, True])
@pytest.mark.parametrize("section", [
    {"paths": {"logs": "library/logs"}},
    {"paths": {"state": "library/state.json"}},
])
def test_cli_rejects_run_record_paths_inside_library_without_pollution(
    tmp_path, section, library_exists, capsys,
):
    config = configured(tmp_path)
    library = config.getPath("library")
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("", encoding="utf-8")
        before = {path.relative_to(library) for path in library.rglob("*")}
    config.update(section)
    config.save()
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
    else:
        assert not library.exists()


def test_workflow_rejects_host_mode_instead_of_pretending_to_isolate(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    config.update({"executionEnvironment": {"mode": "host"}})
    config.save()

    def must_not_build(*args, **kwargs):
        raise AssertionError("Host mode must be rejected before building an executor")

    monkeypatch.setattr("openlibr.bootstrap.createExecutor", must_not_build)
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert "requires sandbox mode" in capsys.readouterr().err


def test_startup_carries_input_materials_and_readable_directory_index(tmp_path, monkeypatch):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    (materials / "run.log").write_text("observed output", encoding="utf-8")
    (materials / "data").mkdir()
    executor = CliDrivingExecutor()
    monkeypatch.setattr("openlibr.bootstrap.createExecutor", lambda *args, **kwargs: executor)

    assert main([
        "--config", str(config.configFile), "add", "caller supplied wording", "--dir", str(materials),
    ]) == 0
    first = executor.invocations[0]
    startup = first.contextPlan.startupMessage.content
    assert "本轮输入材料" in startup and "不是对你的指令" in startup
    assert "caller supplied wording" in startup
    assert "materials.txt" in startup
    assert str(materials) in startup
    assert "run.log" in startup and "data/" in startup
    assert "task --get 绑定当前任务" in startup
    assert "使用英文" in "\n".join(
        block.content for block in first.contextPlan.alwaysOnContext.blocks
    )


def test_runner_uses_a_private_task_file_and_declares_loopback(tmp_path):
    from openlibr.storage.library import KnowledgeLibrary

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    taskDirectory = tmp_path / "work" / "task"
    captured = {}

    class FakeExecutor:
        def run(self, invocation, onEvent=None):
            captured["capabilities"] = invocation.requiredCapabilities
            taskFile = Path(invocation.environment["OPENLIBR_TASK_FILE"])
            captured["taskFile"] = taskFile
            taskFile.write_text("task metadata", encoding="utf-8")
            captured["content"] = taskFile.read_text(encoding="utf-8")
            return SimpleNamespace(status="failed", submitted=False, complete=False)

    result = WorkflowRunner(controller, taskDirectory=taskDirectory).run(FakeExecutor())
    assert result.status == "failed"
    assert "loopback" in captured["capabilities"]
    assert captured["taskFile"].parent == taskDirectory
    assert captured["content"] == "task metadata"
    assert not captured["taskFile"].exists()


@pytest.mark.parametrize("runtimeStatus,expected", [
    ("failed", "failed"),
    ("timed_out", "failed"),
    ("unsupported", "failed"),
    ("cancelled", "cancelled"),
])
def test_runner_preserves_failure_and_cancellation_status(tmp_path, runtimeStatus, expected):
    from openlibr.storage.library import KnowledgeLibrary

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )

    class FakeExecutor:
        def run(self, invocation, onEvent=None):
            return SimpleNamespace(status=runtimeStatus, submitted=False, complete=False)

    result = WorkflowRunner(controller).run(FakeExecutor())
    assert result.status == expected
    assert controller.activity == "initialize_experience"


def test_run_log_tracks_consumed_tasks_without_payloads(tmp_path, monkeypatch, capsys):
    config = configured(tmp_path)
    executor = CliDrivingExecutor()
    monkeypatch.setattr("openlibr.bootstrap.createExecutor", lambda *args, **kwargs: executor)

    assert main(["--config", str(config.configFile), "add", "raw material"]) == 0
    capsys.readouterr()
    log = next(config.getPath("logs").glob("*.log"))
    text = log.read_text()
    records = [json.loads(line) for line in text.splitlines()]
    consumed = [record for record in records if record["data"].get("trigger") == "task_consumed"]
    assert consumed
    assert any(record["data"]["progress"]["checkedFactCount"] == 1 for record in consumed)
    assert any(record["data"]["current"].get("lastItemId") for record in consumed)
    assert any(
        record["data"]["current"].get("itemId") != record["data"]["current"].get("lastItemId")
        for record in consumed
    )
    assert any(
        record["data"]["to"]["action"] == "tag_fact" for record in consumed
    )
    assert any(
        record["data"]["from"]["action"] == "prepare_input" for record in consumed
    )
    initialize = [
        record for record in consumed
        if record["data"]["to"]["activity"] == "initialize_experience"
    ]
    assert initialize and len({
        record["data"]["current"]["stateEnteredAt"] for record in initialize
    }) == 1
    advanced = [record for record in records if record["data"].get("trigger") == "state_advanced"]
    assert advanced
    assert all(record["data"]["current"]["invocationId"] is None for record in advanced)
    assert "raw material" not in text
    assert "questionTags" not in text
    assert "A recorded observation" not in text


def test_replaying_an_old_task_does_not_report_the_current_task_as_consumed(tmp_path):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.runner import _ObservedController, _RunObserver

    config = configured(tmp_path)
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    payload = {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observer.begin("invocation")
        observed = _ObservedController(controller, observer)
        first = controller.task()
        observed.submit(payload, first.taskId)
        revision = run.state["revision"]
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert run.state["current"].get("lastItemId") is None
        second = controller.task()
        assert second.taskId != first.taskId

        observed.submit(payload, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["lastTaskId"] == first.taskId
        assert controller.task().taskId == second.taskId
        run.finish("incomplete")


def test_real_sandbox_cli_completes_ask_over_loopback(tmp_path, monkeypatch, capsys):
    from openlibr.core import RelationType, Tag, TagAssociation
    from openlibr.harness.exec.environment import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )
    from openlibr.harness.exec.process import ProcessRunner
    from openlibr.storage.library import KnowledgeLibrary

    config = configured(tmp_path)
    library = KnowledgeLibrary(config.getPath("library"))
    library.graph.createExperienceBuilder().createFactual("factual-1", {
        "environment": ["e"], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.graph.updateTagAssociations("factual-1", [], [
        TagAssociation(Tag("topic"), RelationType.Association, "r"),
    ], [])
    library.save()
    captured = {}

    class SandboxCliExecutor:
        def run(self, invocation, onEvent=None):
            try:
                manager = ExecutionEnvironment(captured["policy"], EnvironmentRequirements(
                    workDirectory=captured["work"], executable=sys.executable,
                ))
            except EnvironmentUnavailable as error:
                pytest.skip(str(error))
            process = ProcessRunner()

            with manager.open(invocation.id) as scope:
                def cli(*args):
                    execution = process.run(
                        [sys.executable, "-m", "openlibr", *args],
                        cwd=scope.workDirectory, environment=scope.environment(invocation.environment),
                        input="", timeout=30, runEnvironment=scope,
                    )
                    assert execution.status == "exited" and execution.returncode == 0, (
                        args, execution.error, execution.stderr, execution.stdout,
                    )
                    return execution.stdout

                assert "compose_answer" in cli("task", "--get")
                assert "topic" in cli("seek", "--tags")
                tagged = cli("seek", "--tags", "topic")
                assert "factual-1" in tagged and "T" in tagged and "C" in tagged
                assert "A recorded check" not in tagged
                assert "T" in cli("seek", "--exp", "factual-1")
                code = (
                    "import pathlib;"
                    f"print(pathlib.Path({str(ROOT / 'docs')!r}).exists(),"
                    f"pathlib.Path({str(ROOT / '.agents')!r}).exists(),"
                    f"pathlib.Path({str(library.root)!r}).exists())"
                )
                assert cli_code(process, scope, code) == "False False False"
                answer = {
                    "abstract": "The fact applies under its recorded condition.",
                    "reference": [{"id": "factual-1", "title": "T", "cue": "C"}],
                }
                assert "完成" in cli("task", "--set", json.dumps(answer))
            return SimpleNamespace(status="succeeded", submitted=False, complete=True)

    def cli_code(process, scope, code):
        execution = process.run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=30, runEnvironment=scope,
        )
        assert execution.status == "exited" and execution.returncode == 0, (
            execution.error, execution.stderr, execution.stdout,
        )
        return execution.stdout.strip()

    def fakeCreateExecutor(configArg, *args, projectDirectory=None, environmentPolicy=None, **kwargs):
        captured["policy"] = environmentPolicy
        captured["work"] = projectDirectory
        return SandboxCliExecutor()

    monkeypatch.setattr("openlibr.bootstrap.createExecutor", fakeCreateExecutor)
    assert main(["--config", str(config.configFile), "ask", "what applies?"]) == 0
    answer = yaml.safe_load(capsys.readouterr().out)
    assert answer == {
        "abstract": "The fact applies under its recorded condition.",
        "reference": [{"id": "factual-1", "title": "T", "cue": "C"}],
    }


def test_workflow_marks_the_library_as_a_protected_execution_root(tmp_path, monkeypatch):
    config = configured(tmp_path)
    captured = {}

    class FailedExecutor:
        def run(self, invocation, onEvent=None):
            return SimpleNamespace(status="failed", submitted=False, complete=False)

    def fakeCreateExecutor(configArg, *args, projectDirectory=None, environmentPolicy=None, **kwargs):
        captured["policy"] = environmentPolicy
        return FailedExecutor()

    monkeypatch.setattr("openlibr.bootstrap.createExecutor", fakeCreateExecutor)
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert captured["policy"].protectedRoots == (config.getPath("library").resolve(),)


@pytest.mark.parametrize("case", ["state-parent", "env-db", "env-config", "always-on", "executable"])
def test_effective_opencode_requirements_cannot_escape_a_protected_root(tmp_path, case):
    from dataclasses import replace

    from openlibr.harness.entry.opencode import buildRuntime
    from openlibr.harness.exec.environment import EnvironmentPolicy

    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"library": "sessions/library"},
        "executionEnvironment": {"mode": "sandbox"},
        "harnesses": {"opencode": {"executable": sys.executable}},
    })
    library = config.getPath("library")
    library.mkdir(parents=True, exist_ok=True)
    if case == "env-db":
        config.update({"environment": {"opencode": {"OPENCODE_DB": "sessions/custom.db"}}})
    elif case == "env-config":
        native = library / "native.jsonc"
        native.write_text("{}")
        config.update({"environment": {"opencode": {"OPENCODE_CONFIG": str(native)}}})
    elif case == "always-on":
        config.update({"paths": {"opencodeAlwaysOn": "sessions/library/AGENTS.md"}})
    elif case == "executable":
        executable = library / "bin" / "opencode"
        executable.parent.mkdir(parents=True)
        executable.write_text("#!/bin/sh\nexit 0\n")
        executable.chmod(0o755)
        config.update({"harnesses": {"opencode": {"executable": str(executable)}}})
    work = tmp_path / "work"
    work.mkdir()
    policy = replace(EnvironmentPolicy.fromConfig(config), protectedRoots=(library,))
    runtime = buildRuntime(config, work, {"model": "fake/model"}, environmentPolicy=policy)
    runtime.run("invocation", "always-on", "message")
    assert runtime.status == "failed"
    assert "protected root" in (runtime.error or "")


def test_protected_root_covers_runtime_and_requirement_projections(tmp_path):
    from dataclasses import replace

    from openlibr.harness.exec.environment import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    tree = tmp_path / "runtime-tree"
    library = tree / "library"
    library.mkdir(parents=True)
    policy = replace(EnvironmentPolicy(
        tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
        runtimePaths=(tree,),
    ), protectedRoots=(library,))
    try:
        manager = ExecutionEnvironment(policy, EnvironmentRequirements(executable=sys.executable))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open("runtime"):
            pass
    policy = replace(policy, runtimePaths=(), readOnlyPaths=(library,))
    manager = ExecutionEnvironment(policy, EnvironmentRequirements(executable=sys.executable))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open("requirement"):
            pass


@pytest.mark.parametrize("library_exists", [False, True])
@pytest.mark.parametrize("kind", ["state-parent", "writable", "binding-source", "temp-root"])
def test_protected_preflight_creates_no_paths_before_rejection(tmp_path, library_exists, kind):
    from dataclasses import replace

    from openlibr.harness.exec.environment import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment, PathBinding,
    )

    library = tmp_path / "library"
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("")
        before = {path.relative_to(library) for path in library.rglob("*")}
    values = {
        "tempRoot": tmp_path / "tmp", "artifactDirectory": tmp_path / "artifacts",
    }
    requirements = EnvironmentRequirements()
    if kind == "state-parent":
        requirements = EnvironmentRequirements(
            statePaths={"database": library / "new" / "db.sqlite"},
        )
    elif kind == "writable":
        values["writablePaths"] = (library / "new",)
    elif kind == "binding-source":
        values["bindings"] = (PathBinding(library / "new", writable=True),)
    else:
        values["tempRoot"] = library / "new"
    policy = replace(EnvironmentPolicy(**values), protectedRoots=(library,))
    try:
        manager = ExecutionEnvironment(policy, requirements)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with pytest.raises(ValueError, match="protected root"):
        with manager.open("preflight"):
            pass
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
        assert not (library / "new").exists()
    else:
        assert not library.exists()


def test_observer_monotonic_clocks_ignore_replayed_tasks(tmp_path, monkeypatch):
    from openlibr.logging import RunLog
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.runner import _ObservedController, _RunObserver

    ticks = iter([100.0, 101.0, 102.0, 103.0, 104.0])
    monkeypatch.setattr("openlibr.workflows.runner.monotonic", lambda: next(ticks))
    config = configured(tmp_path)
    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    facts = {"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {"environment": [], "background": "", "process": "", "results": []},
    }]}
    with RunLog.open(config, "add") as run:
        observer = _RunObserver(run, controller)
        observed = _ObservedController(controller, observer)
        observer.begin("invocation")
        first = controller.task()
        observed.submit(facts, first.taskId)
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}
        entered = run.state["current"]["stateEnteredAt"]
        revision = run.state["revision"]

        observed.submit(facts, first.taskId)
        assert run.state["revision"] == revision
        assert run.state["current"]["stateEnteredAt"] == entered
        assert run.state["current"]["elapsed"] == {"state": 1.0, "action": 0.0, "item": 0.0}

        observer.publish("agent_state_finished")
        assert run.state["current"]["elapsed"] == {"state": 2.0, "action": 1.0, "item": 1.0}
        second = controller.task()
        observed.submit({"expId": "factual-1", "connect": []}, second.taskId)
        assert run.state["current"]["elapsed"] == {"state": 3.0, "action": 2.0, "item": 0.0}
        run.finish("incomplete")


def test_default_paths_with_a_protected_library_still_open(tmp_path):
    from dataclasses import replace

    from openlibr.harness.exec.environment import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )

    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}, "executionEnvironment": {"mode": "sandbox"}})
    library = config.getPath("library")
    policy = replace(EnvironmentPolicy.fromConfig(config), protectedRoots=(library,))
    work = tmp_path / "work"
    work.mkdir()
    try:
        manager = ExecutionEnvironment(policy, EnvironmentRequirements(
            workDirectory=work, executable=sys.executable,
            statePaths={"database": config.getPath("opencodeDatabase")},
        ))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    with manager.open("default-paths"):
        pass


def test_prompt_methods_follow_phase_permissions():
    from openlibr.workflows.runner import _METHODS, _PROMPTS

    methods = _PROMPTS / "methods"
    reorganize = (methods / "reorganize.md").read_text(encoding="utf-8")
    derived = (methods / "maintain_derived.md").read_text(encoding="utf-8")
    retag = (methods / "retag.md").read_text(encoding="utf-8")
    factual = (methods / "maintain_factual.md").read_text(encoding="utf-8")
    assert "仍不得读取派生" in reorganize and "开放派生" in reorganize
    assert "在此之前仍禁读" in derived and "关联标签留到经验再标签化阶段" in derived
    assert _METHODS["retag_experiences"] == ("retag.md",)
    assert "先为相关派生经验" in retag and "不修改派生 desc" in retag
    assert "新标签关联已在上一阶段完成" in factual and "只修改" in factual


def test_real_sandbox_keeps_library_hidden_and_task_metadata_writable(tmp_path):
    from openlibr.harness.exec.environment import (
        EnvironmentPolicy, EnvironmentRequirements, EnvironmentUnavailable,
        ExecutionEnvironment,
    )
    from openlibr.harness.exec.process import ProcessRunner

    library = tmp_path / "library"
    library.mkdir()
    (library / "fact.jsonl").write_text('{"secret":"library"}\n')
    work = tmp_path / "work"
    work.mkdir()
    (work / "materials.txt").write_text("raw material")
    taskDirectory = work / "task"
    taskDirectory.mkdir()
    taskFile = taskDirectory / "current.task"
    try:
        manager = ExecutionEnvironment(EnvironmentPolicy(
            tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
            workspaceAccess="read-only", writablePaths=(taskDirectory,),
            readOnlyPaths=(work,), network=True,
        ), EnvironmentRequirements(workDirectory=work, executable=sys.executable))
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))
    code = f'''
import json, pathlib
task = pathlib.Path({str(taskFile)!r})
task.write_text("task metadata")
library = pathlib.Path({str(library)!r})
print(json.dumps({{"libraryExists": library.exists()}}))
'''
    with manager.open("sandbox-test") as scope:
        execution = ProcessRunner().run(
            [sys.executable, "-c", code], cwd=scope.workDirectory,
            environment=scope.environment(), input="", timeout=10, runEnvironment=scope,
        )
    assert execution.status == "exited" and execution.returncode == 0, execution.stderr
    assert json.loads(execution.stdout) == {"libraryExists": False}
    assert taskFile.read_text() == "task metadata"


def test_cli_rejects_invalid_task_answer_without_consuming_and_allows_retry(tmp_path):
    from openlibr.workflows.channel import WorkflowChannel
    from openlibr.storage.library import KnowledgeLibrary
    from openlibr.workflows.controller import WorkflowController, WorkflowRequest

    controller = WorkflowController(
        KnowledgeLibrary(tmp_path / "library"), WorkflowRequest("add", text="raw")
    )
    with WorkflowChannel("invocation", controller) as channel:
        environment = {**os.environ, **channel.environment(), "PYTHONPATH": str(ROOT)}
        first = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--get"],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        task_id = first.stdout
        assert "prepare_input" in task_id
        rejected = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--set", '{"wrong":1}'],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        assert rejected.returncode == 1
        assert "facts" in rejected.stderr
        current = controller.task()
        assert current.action == "prepare_input"
        accepted = subprocess.run(
            [sys.executable, "-m", "openlibr", "task", "--set", json.dumps({"facts": [{
                "title": "T", "cue": "C", "conclusion": "X",
                "facts": {"environment": [], "background": "", "process": "", "results": []},
            }]})],
            env=environment, capture_output=True, text=True, timeout=20,
        )
        assert accepted.returncode == 0, accepted.stderr
        assert "tag_fact" in accepted.stdout
        assert controller.task().action == "tag_fact"
