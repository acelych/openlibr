"""The LibView Agent boundary reads Agent-owned config, cache and contexts."""

from __future__ import annotations

import json
import stat

import pytest

from libview.admin import AgentChecksService
from libview.admin.agent import AgentSettingsService
from libview.monitor import ApiError
from openlibr.agent import (
    AgentConfig,
    EnvironmentPolicy,
    Harness,
    HarnessConfig,
    ModelSpec,
    PathConfig,
)

pytestmark = pytest.mark.unit


class AgentSettingsHarness(Harness):
    name = "settings-test"

    def listModels(self):
        return [ModelSpec("vendor", "model", "high")]

    def _executeNative(self) -> None:
        return None


class CustomSettingsHarness(AgentSettingsHarness):
    name = "custom-settings"

    @classmethod
    def formatModel(cls, model: ModelSpec) -> str:
        return f"{model.provider}::{model.name}"


class ProtectedFailureHarness(AgentSettingsHarness):
    name = "protected-failure"

    @classmethod
    def protectedPaths(cls, cfg, *, environment=None):
        raise RuntimeError("protected roots are unavailable")


def configured(tmp_path, harness=AgentSettingsHarness) -> AgentSettingsService:
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    AgentConfig(
        PathConfig(tmp_path, directory),
        harness=HarnessConfig(harness, {}),
        exec=EnvironmentPolicy(mode="host", inherit_home=True),
    ).saveTo(directory, expectedRevision=None)
    return AgentSettingsService(
        directory, implementations={harness.name: harness},
    )


def test_agent_view_reports_the_agent_owned_boundary(tmp_path):
    service = configured(tmp_path)
    service.contextDirectory.mkdir(parents=True)
    (service.contextDirectory / "ctx.json").write_text("{}")

    view = service.view()

    assert view["configPath"] == str(service.configFile)
    assert view["exists"] is True
    assert view["harness"]["name"] == AgentSettingsHarness.name
    assert view["contextsPath"] == str(service.contextDirectory)
    assert view["models"]["available"] is False
    assert view["fieldNotes"]["paths.workspace"]
    assert service.contexts() == ["ctx"]


def test_agent_models_refresh_writes_the_cache(tmp_path):
    service = configured(tmp_path)

    view = service.models(refresh=True)

    assert view["available"] is True
    assert view["stale"] is False
    assert view["models"] == ["vendor/model"]
    assert view["entries"] == [{
        "label": "vendor/model",
        "provider": "vendor",
        "name": "model",
        "reasoning": "high",
        "contextWindow": None,
    }]
    document = json.loads(service.modelsFile.read_text())
    assert document["harness"] == AgentSettingsHarness.name
    assert document["stale"] is False


def test_refresh_repairs_a_corrupt_model_cache(tmp_path):
    service = configured(tmp_path)
    service.modelsFile.write_text("{not json", encoding="utf-8")

    view = service.refreshModels()

    assert view["available"] is True
    assert view["stale"] is False
    assert view["models"] == ["vendor/model"]
    assert service.models()["models"] == ["vendor/model"]


def test_stale_or_missing_model_cache_fails_closed(tmp_path):
    service = configured(tmp_path)
    with pytest.raises(ApiError, match="not been discovered"):
        service.models()

    service.refreshModels()
    AgentConfig.invalidateModels(root=service.directory)
    with pytest.raises(ApiError, match="stale"):
        service.models()


def test_injected_agent_implementation_drives_products_update_and_format(tmp_path):
    service = configured(tmp_path, harness=CustomSettingsHarness)

    assert [product["name"] for product in service.products()] == [
        CustomSettingsHarness.name,
    ]
    assert service.models(refresh=True)["models"] == ["vendor::model"]

    updated = service.update({
        "revision": service.revision(),
        "patch": {"harness": {"options": {"mode": "custom"}}},
    })

    assert updated["harness"]["name"] == CustomSettingsHarness.name
    assert updated["values"]["harness"]["options"] == {"mode": "custom"}
    assert service.load().harness.impl is CustomSettingsHarness


def test_agent_checks_fail_closed_when_protected_paths_raise(tmp_path):
    service = configured(tmp_path, harness=ProtectedFailureHarness)

    checks = AgentChecksService(service).view()["checks"]

    protected = next(
        item for item in checks
        if item["name"] == f"agent.{ProtectedFailureHarness.name}.protectedPaths"
    )
    assert protected["status"] == "unavailable"
    assert "protected paths failed" in protected["detail"]


def test_agent_update_rejects_protected_paths_failure_without_writing(tmp_path):
    service = configured(tmp_path, harness=ProtectedFailureHarness)
    before = service.configFile.read_bytes()

    with pytest.raises(ApiError) as caught:
        service.update({
            "revision": service.revision(),
            "patch": {"harness": {"options": {"mode": "changed"}}},
        })

    assert caught.value.statusCode == 422
    assert "protected paths failed" in caught.value.message
    assert service.configFile.read_bytes() == before


def test_agent_create_rejects_protected_paths_failure_without_writing(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    service = AgentSettingsService(
        directory,
        implementations={ProtectedFailureHarness.name: ProtectedFailureHarness},
    )

    with pytest.raises(ApiError) as caught:
        service.create({"harness": {"impl": ProtectedFailureHarness.name}})

    assert caught.value.statusCode == 422
    assert "protected paths failed" in caught.value.message
    assert not service.configFile.exists()
    assert not directory.exists()
    assert not (directory.parent / f".{service.configFile.name}.lock").exists()


def test_first_agent_create_failure_leaves_no_directory_or_lock(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    service = AgentSettingsService(
        directory,
        implementations={AgentSettingsHarness.name: AgentSettingsHarness},
    )

    with pytest.raises(ApiError) as caught:
        service.create({})

    assert caught.value.statusCode == 422
    assert not service.configFile.exists()
    assert not directory.exists()
    assert not (
        directory.parent / f".{service.configFile.name}.lock"
    ).exists()


def test_first_agent_create_save_failure_cleans_directory_and_lock(
    tmp_path, monkeypatch,
):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    service = AgentSettingsService(
        directory,
        implementations={AgentSettingsHarness.name: AgentSettingsHarness},
    )

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(AgentConfig, "saveTo", fail)

    with pytest.raises(ApiError) as caught:
        service.create({"harness": {"impl": AgentSettingsHarness.name}})

    assert caught.value.statusCode == 422
    assert not service.configFile.exists()
    assert not directory.exists()
    assert not (directory.parent / f".{service.configFile.name}.lock").exists()


def test_first_agent_create_uses_private_directory_and_file_permissions(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    service = AgentSettingsService(
        directory,
        implementations={AgentSettingsHarness.name: AgentSettingsHarness},
    )

    service.create({"harness": {"impl": AgentSettingsHarness.name}})

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(service.configFile.stat().st_mode) == 0o600


def test_missing_agent_configuration_is_reported_not_created(tmp_path):
    service = AgentSettingsService(AgentConfig.adapterDirectory(tmp_path / "missing"))

    view = service.view()

    assert view["exists"] is False
    assert view["harness"] is None
    assert not (tmp_path / "missing").exists()


def test_first_agent_configuration_is_created_through_agent_config(tmp_path):
    directory = AgentConfig.adapterDirectory(tmp_path / "agent")
    service = AgentSettingsService(
        directory,
        implementations={AgentSettingsHarness.name: AgentSettingsHarness},
    )
    assert service.view()["exists"] is False

    AgentConfig(
        PathConfig(tmp_path, directory),
        harness=HarnessConfig(AgentSettingsHarness, {}),
        exec=EnvironmentPolicy(mode="host", inherit_home=True),
    ).saveTo(directory, expectedRevision=None)

    view = service.view()
    assert view["exists"] is True
    assert view["harness"]["name"] == AgentSettingsHarness.name
    assert service.configFile.is_file()
