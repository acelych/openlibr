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
    Harness,
    HarnessConfig,
    HarnessProducts,
    ModelSpec,
    ProviderConfig,
)
from openlibr.config import Config

pytestmark = pytest.mark.unit


class AgentSettingsHarness(Harness):
    name = "settings-test"

    def listModels(self):
        return [ModelSpec("vendor", "model", "high")]

    def execute(self) -> None:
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


class EnvironmentRecordingHarness(AgentSettingsHarness):
    name = "environment-recording"
    seen: dict[str, str] | None = None

    @classmethod
    def protectedPaths(cls, cfg, *, environment=None):
        cls.seen = None if environment is None else dict(environment)
        return ()


@pytest.fixture(autouse=True)
def registeredHarnesses(monkeypatch):
    products = HarnessProducts.mapping()
    for harness in (
        AgentSettingsHarness, CustomSettingsHarness, ProtectedFailureHarness,
        EnvironmentRecordingHarness,
    ):
        products[harness.name] = harness
    monkeypatch.setattr(HarnessProducts, "_products", products)


def selectHarness(tmp_path, harness=None):
    path = tmp_path / "openlibr" / "config.json"
    values = Config.defaults()
    values["harness"] = None if harness is None else harness.name
    Config(path, values).save()
    return path


def service(tmp_path, harness=AgentSettingsHarness) -> AgentSettingsService:
    implementations = {} if harness is None else {harness.name: harness}
    return AgentSettingsService(
        AgentConfig.adapterDirectory(tmp_path / "agent"),
        implementations=implementations,
        openLibrConfigPath=selectHarness(tmp_path, harness),
    )


def configured(tmp_path, harness=AgentSettingsHarness) -> AgentSettingsService:
    settings = service(tmp_path, harness=harness)
    AgentConfig(
        None if harness is None else HarnessConfig(harness),
        provider_config=ProviderConfig(),
    ).saveTo(settings.directory, expectedRevision=None)
    return settings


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
    assert view["fieldNotes"]["provider_config"]
    assert set(view["values"]) == {"provider_config", "revision"}
    assert "harness" not in view["values"]
    assert service.contexts() == ["ctx"]


def test_agent_models_refresh_writes_the_cache(tmp_path):
    service = configured(tmp_path)

    view = service.models(refresh=True)

    assert view["available"] is True
    assert view["stale"] is False
    assert view["models"] == ["vendor/model"]
    assert view["entries"] == [{
        "selector": "vendor/model",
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
    models = service.models(refresh=True)
    assert models["models"] == ["vendor::model"]
    assert models["entries"][0]["selector"] == "vendor/model"
    assert models["entries"][0]["label"] == "vendor::model"

    updated = service.update({
        "revision": service.revision(),
        "patch": {"provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        }},
    })

    assert updated["harness"]["name"] == CustomSettingsHarness.name
    assert updated["values"]["provider_config"]["vendor"]["api_key"] == "secret"
    assert "harness" not in updated["values"]
    assert service.load().harness.impl is CustomSettingsHarness


def test_agent_protected_paths_receive_the_explicit_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODE_CONFIG", "/from-process/config.json")
    service = AgentSettingsService(
        AgentConfig.adapterDirectory(tmp_path / "agent"),
        implementations={EnvironmentRecordingHarness.name: EnvironmentRecordingHarness},
        openLibrConfigPath=selectHarness(tmp_path, EnvironmentRecordingHarness),
        environment={"OPENCODE_CONFIG": "/explicit/config.json"},
    )
    AgentConfig(
        HarnessConfig(EnvironmentRecordingHarness),
        provider_config=ProviderConfig(),
    ).saveTo(service.directory, expectedRevision=None)

    service.protectedPaths(service.load())

    assert EnvironmentRecordingHarness.seen == {
        "OPENCODE_CONFIG": "/explicit/config.json",
    }


def test_agent_protected_paths_do_not_fall_back_to_process_environment(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("OPENCODE_CONFIG", "/from-process/config.json")
    service = configured(tmp_path, harness=EnvironmentRecordingHarness)

    service.protectedPaths(service.load())

    assert EnvironmentRecordingHarness.seen == {}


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
            "patch": {"provider_config": {
                "vendor": {
                    "gateway": "https://example.test/v1",
                    "api_key": "secret",
                    "models": [{"name": "model"}],
                },
            }},
        })

    assert caught.value.status_code == 422
    assert "protected paths failed" in caught.value.message
    assert service.configFile.read_bytes() == before


def test_agent_create_rejects_protected_paths_failure_without_writing(tmp_path):
    settings = service(tmp_path, harness=ProtectedFailureHarness)

    with pytest.raises(ApiError) as caught:
        settings.create({"provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        }})

    assert caught.value.status_code == 422
    assert "protected paths failed" in caught.value.message
    assert not settings.configFile.exists()
    assert not settings.directory.exists()
    assert not (
        settings.directory.parent / f".{settings.configFile.name}.lock"
    ).exists()


def test_first_agent_create_failure_leaves_no_directory_or_lock(tmp_path):
    settings = service(tmp_path, harness=None)

    with pytest.raises(ApiError) as caught:
        settings.create({})

    assert caught.value.status_code == 422
    assert "Harness impl" in caught.value.message
    assert not settings.configFile.exists()
    assert not settings.directory.exists()
    assert not (
        settings.directory.parent / f".{settings.configFile.name}.lock"
    ).exists()


def test_first_agent_create_save_failure_cleans_directory_and_lock(
    tmp_path, monkeypatch,
):
    settings = service(tmp_path)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(AgentConfig, "saveTo", fail)

    with pytest.raises(ApiError) as caught:
        settings.create({"provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        }})

    assert caught.value.status_code == 422
    assert not settings.configFile.exists()
    assert not settings.directory.exists()
    assert not (
        settings.directory.parent / f".{settings.configFile.name}.lock"
    ).exists()


def test_first_agent_create_uses_private_directory_and_file_permissions(tmp_path):
    settings = service(tmp_path)

    settings.create({"provider_config": {
        "vendor": {
            "gateway": "https://example.test/v1",
            "api_key": "secret",
            "models": [{"name": "model"}],
        },
    }})

    assert stat.S_IMODE(settings.directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(settings.configFile.stat().st_mode) == 0o600


def test_missing_agent_configuration_is_reported_not_created(tmp_path):
    service = AgentSettingsService(AgentConfig.adapterDirectory(tmp_path / "missing"))

    view = service.view()

    assert view["exists"] is False
    assert view["harness"] is None
    assert not (tmp_path / "missing").exists()


def test_first_agent_configuration_is_created_through_agent_config(tmp_path):
    settings = service(tmp_path)
    assert settings.view()["exists"] is False

    AgentConfig(
        HarnessConfig(AgentSettingsHarness), provider_config=ProviderConfig(),
    ).saveTo(settings.directory, expectedRevision=None)

    view = settings.view()
    assert view["exists"] is True
    assert view["harness"]["name"] == AgentSettingsHarness.name
    assert set(view["values"]) == {"provider_config", "revision"}
    assert settings.configFile.is_file()
