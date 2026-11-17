"""Workflow isolation and preflight validators at the assembly boundary."""

from dataclasses import replace

import pytest

from openlibr import Config
from openlibr.agent import (
    AgentConfig,
    AgentContext,
    AgentResult,
    EnvironmentPolicy,
    HarnessConfig,
    PathBinding,
)
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.assembly.isolation import WorkflowIsolation
from openlibr.assembly.target import WorkflowTarget
from openlibr.cli.main import main
from openlibr.cli.workflows import runAdd
from openlibr.workflows.controller import WorkflowRequest


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(tmp_path / "agent"))


def writeAgentConfig(tmp_path):
    directory = AgentConfig.adapterDirectory()
    AgentConfig(HarnessConfig(OpenCodeHarness)).saveTo(directory)
    return directory


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": "library"}})
    config.save()
    writeAgentConfig(tmp_path)
    return config


def sandboxPolicy(tmp_path, **overrides):
    return replace(
        EnvironmentPolicy(
            mode="sandbox", inherit_home=False,
            temp_root=tmp_path / "tmp",
            artifact_directory=tmp_path / "artifacts",
        ),
        **overrides,
    )


@pytest.mark.parametrize("resource", [
    "read-only", "writable", "binding", "runtime",
    "state", "temporary", "artifacts",
])
def test_workflow_rejects_mounts_or_resource_paths_overlapping_the_library(
    tmp_path, resource,
):
    config = configured(tmp_path)
    library = config.getPath("library")
    if resource in {"state", "temporary", "artifacts"}:
        config.update({"paths": {resource: f"library/{resource}"}})
        with pytest.raises(ValueError, match="must not overlap the knowledge library"):
            runAdd(config, WorkflowRequest("add", text="raw"), None)
        return
    fields = {
        "read-only": {"read_only_paths": (library,)},
        "writable": {"writable_paths": (library,)},
        "binding": {"bindings": (PathBinding(library),)},
        "runtime": {"runtime_paths": (tmp_path,)},
    }[resource]
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library), sandboxPolicy(tmp_path, **fields),
        )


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
    library = config.getPath("library")
    outside = tmp_path / "outside"
    outside.mkdir()
    policy = sandboxPolicy(
        tmp_path, bindings=(PathBinding(outside, str(library)),),
    )
    with pytest.raises(ValueError, match="binding target must not overlap"):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library), policy,
        )


@pytest.mark.parametrize("target,message", [
    ("relative/target", "Binding target must be absolute"),
    ("/tmp/../escape", "Binding target must be absolute"),
    ("${UNKNOWN}/target", "Unsupported binding target placeholder"),
])
def test_workflow_rejects_binding_targets_exec_does_not_allow(tmp_path, target, message):
    config = configured(tmp_path)
    library = config.getPath("library")
    outside = tmp_path / "outside"
    outside.mkdir()
    policy = sandboxPolicy(tmp_path, bindings=(PathBinding(outside, target),))
    with pytest.raises(ValueError, match=message):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library), policy,
        )


@pytest.mark.parametrize("kind", ["writable", "binding"])
def test_workflow_rejects_writable_resources_overlapping_material(tmp_path, kind):
    config = configured(tmp_path)
    library = config.getPath("library")
    materials = tmp_path / "materials"
    materials.mkdir()
    writable = materials / "writable"
    fields = (
        {"writable_paths": (writable,)}
        if kind == "writable"
        else {"bindings": (PathBinding(writable, writable=True),)}
    )
    with pytest.raises(ValueError, match="must not overlap material directory"):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library, materialPaths=(materials,)),
            sandboxPolicy(tmp_path, **fields),
        )


def test_workflow_rejects_temporary_directory_inside_material(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    materials = tmp_path / "materials"
    materials.mkdir()
    with pytest.raises(ValueError, match="Temporary directory must not be inside"):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library, materialPaths=(materials,)),
            sandboxPolicy(tmp_path, temp_root=materials / "tmp"),
        )
    assert not (materials / "tmp").exists()


def test_material_below_temporary_root_can_be_sibling_of_private_work(tmp_path, monkeypatch):
    config = configured(tmp_path)
    config.update({"paths": {"temporary": "scratch"}})
    materials = tmp_path / "scratch" / "materials"
    materials.mkdir(parents=True)

    class StoppedAgent:
        def newContext(self):
            return AgentContext("stopped", tmp_path / "work")

        def run(self, context, message):
            return AgentResult("failed")

    monkeypatch.setattr(
        "openlibr.assembly.workflow.Agent", lambda *args, **kwargs: StoppedAgent(),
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


def test_workflow_rejects_host_mode_instead_of_pretending_to_isolate(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    with pytest.raises(ValueError, match="requires sandbox mode"):
        WorkflowIsolation(resourcePaths={"library": library}).verify(
            WorkflowTarget(libraryRoot=library),
            EnvironmentPolicy(mode="host", inherit_home=True),
        )
