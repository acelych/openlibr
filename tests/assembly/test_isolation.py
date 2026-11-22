"""Workflow isolation and preflight validators at the assembly boundary."""

from pathlib import Path

import pytest

from openlibr import Config
from openlibr.agent import AgentConfigBuilder, AgentContext, AgentResult
from openlibr.agent.harness.entry import OpenCodeHarness
from openlibr.cli.main import main
from openlibr.cli.workflows import runAdd
from openlibr.pipeline import createWorkflowAgent, validateWorkflowResources
from openlibr.workflows.controller import WorkflowRequest


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def agentHome(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(tmp_path / "agent"))


def writeAgentConfig():
    from os import environ

    directory = Path(environ["OPENLIBR_AGENT_DIR"])
    AgentConfigBuilder.createFrom(directory, {"provider_config": {}}, impl=OpenCodeHarness)
    return directory


def configured(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"paths": {"library": str(tmp_path / "library")}})
    config.save()
    writeAgentConfig()
    return config


@pytest.mark.parametrize("material", ["exact", "nested"])
def test_workflow_rejects_materials_overlapping_the_library(tmp_path, material):
    config = configured(tmp_path)
    library = config.getPath("library")
    path = library if material == "exact" else library / "nested"
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        validateWorkflowResources(config, (path,), library)


@pytest.mark.parametrize("resource", ["state", "temporary", "artifacts"])
def test_workflow_rejects_resource_paths_overlapping_the_library(
    tmp_path, resource,
):
    config = configured(tmp_path)
    library = config.getPath("library")
    config.update({"paths": {resource: str(library / resource)}})
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        runAdd(config, WorkflowRequest("add", text="raw"))


def test_workflow_rejects_relative_workspace(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    with pytest.raises(ValueError, match="Workspace must be absolute"):
        validateWorkflowResources(
            config, (), library, workspace=Path("relative-work"),
        )


def test_workflow_rejects_material_with_symlink_ancestor(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    real = tmp_path / "real"
    material = real / "materials"
    material.mkdir(parents=True)
    link = tmp_path / "linked"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink ancestor"):
        validateWorkflowResources(config, (link / "materials",), library)


def test_workflow_rejects_workspace_with_symlink_ancestor(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    real = tmp_path / "real"
    work = real / "work"
    work.mkdir(parents=True)
    link = tmp_path / "linked"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink ancestor"):
        validateWorkflowResources(config, (), library, workspace=link / "work")


@pytest.mark.parametrize("library_exists", [False, True])
def test_workflow_preflight_rejects_temporary_before_creating_it(tmp_path, library_exists):
    config = configured(tmp_path)
    library = config.getPath("library")
    if library_exists:
        library.mkdir()
        (library / "fact.jsonl").write_text("", encoding="utf-8")
        before = {path.relative_to(library) for path in library.rglob("*")}
    config.update({"paths": {"temporary": str(library / "new")}})
    config.save()
    with pytest.raises(ValueError, match="must not overlap the knowledge library"):
        validateWorkflowResources(config, (), library)
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
        assert not (library / "new").exists()
    else:
        assert not library.exists()


def test_workflow_rejects_task_directory_overlapping_material(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    materials = tmp_path / "materials"
    materials.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    task = materials / "task"
    with pytest.raises(ValueError, match="must not overlap material directory"):
        createWorkflowAgent(
            config, work, (materials,), taskDirectory=task,
            libraryRoot=library,
        )


def test_workflow_rejects_workspace_inside_material(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    materials = tmp_path / "materials"
    materials.mkdir()
    with pytest.raises(ValueError, match="Workspace must not overlap material"):
        validateWorkflowResources(
            config, (materials,), library, workspace=materials / "work",
        )


def test_workflow_rejects_relative_material_paths(tmp_path):
    config = configured(tmp_path)
    library = config.getPath("library")
    with pytest.raises(ValueError, match="must be absolute"):
        validateWorkflowResources(config, (Path("relative"),), library)


def test_material_below_temporary_root_can_be_sibling_of_private_work(tmp_path, monkeypatch):
    config = configured(tmp_path)
    config.update({"paths": {"temporary": str(tmp_path / "scratch")}})
    materials = tmp_path / "scratch" / "materials"
    materials.mkdir(parents=True)
    workspaces = []

    class StoppedAgent:
        def newContext(self):
            return AgentContext("stopped")

        def run(self, context, message):
            return AgentResult("failed")

        def close(self):
            return None

    def stoppedAgent(builder):
        workspaces.append(builder.env.workspace())
        return StoppedAgent()

    monkeypatch.setattr("openlibr.workflows.invocation.Agent", stoppedAgent)
    result = runAdd(
        config, WorkflowRequest("add", text="raw", materials=(str(materials),)),
    )
    assert result.status == "failed"
    assert len(workspaces) == 1
    assert workspaces[0].parent == materials.parent
    assert workspaces[0] != materials


def test_material_containing_temporary_root_is_rejected_before_writes(tmp_path, capsys):
    config = configured(tmp_path)
    materials = tmp_path / "materials"
    materials.mkdir()
    config.update({"paths": {
        "temporary": str(materials / "scratch"),
        "logs": str(tmp_path / "logs"),
        "state": str(tmp_path / "state.json"),
    }})
    config.save()

    assert main(["--config", str(config.configFile), "add", "raw", str(materials)]) == 1
    assert "Temporary directory must not overlap material" in capsys.readouterr().err
    assert list(materials.iterdir()) == []
    assert not config.getPath("library").exists()
    assert not config.getPath("state").exists()
    assert not config.getPath("logs").exists()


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
    name, value = next(iter(section["paths"].items()))
    config.update({"paths": {name: str(library / Path(value).name)}})
    config.save()
    assert main(["--config", str(config.configFile), "add", "raw"]) == 1
    assert "must not overlap the knowledge library" in capsys.readouterr().err
    if library_exists:
        assert {path.relative_to(library) for path in library.rglob("*")} == before
    else:
        assert not library.exists()
