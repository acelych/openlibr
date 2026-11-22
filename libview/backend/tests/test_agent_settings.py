"""The LibView Agent boundary reads Agent-owned config, cache and contexts."""

from __future__ import annotations

import json
from pathlib import Path
import stat

import pytest

from libview.admin import AgentChecksService
from libview.admin.agent import AgentSettingsService
from libview.admin.library import LibraryPathPolicy
from libview.admin.paths import PathSafety
from libview.monitor import ApiError
from openlibr.agent import (
    AgentConfig,
    Harness,
    HarnessProducts,
    ModelSpec,
)
from openlibr.agent.harness.entry import OpenCodeHarness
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


class EnvironmentPrerequisiteHarness(AgentSettingsHarness):
    name = "environment-prerequisite"

    @classmethod
    def prerequisitePaths(cls, cfg):
        return ((
            "CLI executable",
            Path(cfg.env.env_vals["PATH"]) / "probe-tool",
        ),)


class MissingPrerequisiteHarness(AgentSettingsHarness):
    name = "missing-prerequisite"

    @classmethod
    def prerequisitePaths(cls, cfg):
        return ((
            "HTTP worker",
            Path("/nonexistent/openlibr-http-worker"),
        ),)


class VersionedHarness(AgentSettingsHarness):
    name = "versioned"
    supportedVersion = "1.2.3"


class CountingValidationHarness(AgentSettingsHarness):
    name = "counting-validation"
    validations = 0

    @classmethod
    def _validateFixedConfig(cls, cfg):
        cls.validations += 1


class ModelEnvironmentHarness(AgentSettingsHarness):
    name = "model-environment"
    seen: dict[str, str] | None = None

    def listModels(self):
        type(self).seen = dict(self.cfg.env.env_vals)
        return [ModelSpec("vendor", "model")]


@pytest.fixture(autouse=True)
def registeredHarnesses(monkeypatch):
    products = HarnessProducts.mapping()
    for harness in (
        AgentSettingsHarness, CustomSettingsHarness,
        EnvironmentPrerequisiteHarness,
        MissingPrerequisiteHarness, VersionedHarness, ModelEnvironmentHarness,
        CountingValidationHarness,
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
        environment={},
    )


def configured(tmp_path, harness=AgentSettingsHarness) -> AgentSettingsService:
    settings = service(tmp_path, harness=harness)
    AgentConfig.createFrom(
        settings.directory, {}, impl=AgentSettingsHarness,
    )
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


@pytest.mark.parametrize(
    "resource",
    ["config", "state", "logs", "temporary", "artifacts", "workspace", "agent"],
)
def test_library_path_policy_rejects_owned_resources(tmp_path, resource):
    values = Config.defaults()
    values["paths"].update({
        "workspace": str(tmp_path / "workspace"),
        "temporary": str(tmp_path / "temporary"),
        "artifacts": str(tmp_path / "artifacts"),
        "state": str(tmp_path / "state.json"),
        "logs": str(tmp_path / "logs"),
    })
    config = Config(tmp_path / "config.json", values)
    service = configured(tmp_path)
    candidate = {
        "config": config.configFile,
        "state": config.getPath("state"),
        "logs": config.getPath("logs"),
        "temporary": config.getPath("temporary"),
        "artifacts": config.getPath("artifacts"),
        "workspace": config.getPath("workspace"),
        "agent": service.directory,
    }[resource]

    with pytest.raises(ApiError, match="overlaps"):
        LibraryPathPolicy(service, PathSafety()).assertOverlap(
            config, candidate,
        )


def test_agent_layout_filenames_are_owned_by_agent_config(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(AgentConfig, "CONFIG_FILENAME", "agent.conf")
    monkeypatch.setattr(AgentConfig, "MODELS_FILENAME", "models.conf")
    monkeypatch.setattr(AgentConfig, "CONTEXTS_DIRECTORY", "contexts-custom")
    settings = service(tmp_path)

    assert settings.configFile == settings.directory / "agent.conf"
    assert settings.modelsFile == settings.directory / "models.conf"
    assert settings.contextDirectory == settings.directory / "contexts-custom"

    unconfigured = settings.view()
    assert unconfigured["exists"] is False
    assert unconfigured["configPath"] == str(settings.configFile)
    assert unconfigured["contextsPath"] == str(settings.contextDirectory)
    assert unconfigured["contexts"] == []
    assert not settings.directory.exists()

    AgentConfig.createFrom(settings.directory, {}, impl=AgentSettingsHarness)
    assert settings.configFile.is_file()
    assert not (settings.directory / "config.json").exists()
    assert not settings.modelsFile.exists()

    settings.contextDirectory.mkdir(parents=True)
    (settings.contextDirectory / "ctx.json").write_text("{}", encoding="utf-8")
    (settings.directory / "config.json").write_text("{decoy}", encoding="utf-8")
    (settings.directory / "models.json").write_text("{decoy}", encoding="utf-8")
    (settings.directory / "contexts").mkdir()
    (settings.directory / "contexts" / "stale.json").write_text(
        "{}", encoding="utf-8",
    )

    configured = settings.view()
    assert configured["exists"] is True
    assert "problem" not in configured
    assert configured["configPath"] == str(settings.configFile)
    assert configured["contextsPath"] == str(settings.contextDirectory)
    assert configured["contexts"] == ["ctx"]
    assert configured["models"]["available"] is False
    assert configured["models"]["reason"] == (
        "The model cache has not been discovered yet"
    )
    assert (
        settings.directory / "config.json"
    ).read_text(encoding="utf-8") == "{decoy}"
    assert (
        settings.directory / "models.json"
    ).read_text(encoding="utf-8") == "{decoy}"


def test_default_agent_directory_position_is_owned_by_agent_config(
    monkeypatch,
):
    monkeypatch.delenv(AgentConfig.ENVIRONMENT, raising=False)
    monkeypatch.setattr(
        AgentConfig, "DEFAULT_ADAPTER", Path("owned") / "adapter",
    )

    settings = AgentSettingsService()

    assert settings.directory == Path.home() / "owned" / "adapter"
    assert settings.configFile == (
        settings.directory / AgentConfig.CONFIG_FILENAME
    )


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
    AgentConfig.loadFrom(service.directory).invalidateModels()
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

    AgentConfig.createFrom(settings.directory, {}, impl=AgentSettingsHarness)

    view = settings.view()
    assert view["exists"] is True
    assert view["harness"]["name"] == AgentSettingsHarness.name
    assert set(view["values"]) == {"provider_config", "revision"}
    assert settings.configFile.is_file()


def serviceWithEnvironment(tmp_path, harness, environment):
    service = AgentSettingsService(
        AgentConfig.adapterDirectory(tmp_path / "agent"),
        implementations={harness.name: harness},
        openLibrConfigPath=selectHarness(tmp_path, harness),
        environment=environment,
    )
    AgentConfig.createFrom(service.directory, {}, impl=harness)
    return service


def probeScript(directory, version):
    directory.mkdir(parents=True)
    script = directory / "probe-tool"
    script.write_text(
        f"#!/bin/sh\nprintf '{version}\\n'\n", encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_agent_checks_resolve_prerequisites_with_the_configured_environment(
    tmp_path,
):
    binDirectory = tmp_path / "bin"
    probeScript(binDirectory, "1.2.3")
    service = serviceWithEnvironment(
        tmp_path, EnvironmentPrerequisiteHarness, {"PATH": str(binDirectory)},
    )

    payload = AgentChecksService(service).view()["checks"]
    names = [item["name"] for item in payload]
    assert names.count(f"agent.{EnvironmentPrerequisiteHarness.name}") == 1
    checks = {item["name"]: item for item in payload}

    assert checks[f"agent.{EnvironmentPrerequisiteHarness.name}"]["status"] == "ready"


def test_agent_checks_report_a_missing_prerequisite_resource(tmp_path):
    service = serviceWithEnvironment(tmp_path, MissingPrerequisiteHarness, {})

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    result = checks[f"agent.{MissingPrerequisiteHarness.name}"]

    assert result["status"] == "unavailable"
    assert "HTTP worker resource is missing" in result["detail"]


def test_agent_checks_do_not_force_unavailability_from_a_version_declaration(
    tmp_path,
):
    service = serviceWithEnvironment(tmp_path, VersionedHarness, {})

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    result = checks[f"agent.{VersionedHarness.name}"]

    assert result["status"] == "ready"
    assert VersionedHarness.supportedVersion not in result["detail"]
    assert "no model request" in result["detail"]


def opencodeScript(directory, version):
    directory.mkdir(parents=True)
    script = directory / "opencode"
    script.write_text(
        f"#!/bin/sh\nprintf '{version}\\n'\n", encoding="utf-8",
    )
    script.chmod(0o755)
    return script


@pytest.mark.parametrize("version", ["1.19.5", "1.19.10"])
def test_agent_checks_consume_a_supported_product_version(tmp_path, version):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, version)
    service = serviceWithEnvironment(
        tmp_path, OpenCodeHarness, {"PATH": str(binDirectory)},
    )

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    result = checks[f"agent.{OpenCodeHarness.name}"]

    assert result["status"] == "ready"
    assert "no model request" in result["detail"]


def test_agent_checks_report_an_unsupported_product_version(tmp_path):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, "1.19.3")
    service = serviceWithEnvironment(
        tmp_path, OpenCodeHarness, {"PATH": str(binDirectory)},
    )

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    result = checks[f"agent.{OpenCodeHarness.name}"]

    assert result["status"] == "unavailable"
    assert "1.19.3" in result["detail"]
    assert OpenCodeHarness.supportedVersion in result["detail"]


def test_agent_checks_validate_the_loaded_configuration_once(tmp_path):
    service = serviceWithEnvironment(tmp_path, CountingValidationHarness, {})
    CountingValidationHarness.validations = 0

    AgentChecksService(service).view()

    assert CountingValidationHarness.validations == 1


def test_model_refresh_uses_the_actual_environment(tmp_path):
    environment = {"MARKER": "value"}
    service = serviceWithEnvironment(tmp_path, ModelEnvironmentHarness, environment)

    service.models(refresh=True)

    assert ModelEnvironmentHarness.seen == environment


def test_model_refresh_validates_through_discovery_once(tmp_path):
    service = serviceWithEnvironment(tmp_path, CountingValidationHarness, {})
    CountingValidationHarness.validations = 0

    service.models(refresh=True)

    assert CountingValidationHarness.validations == 1


def test_foreign_model_cache_is_not_reported_as_available(tmp_path):
    service = configured(tmp_path)
    AgentConfig.loadFrom(service.directory).saveModels(
        [ModelSpec("vendor", "model")], harness="another-product",
    )

    view = service.view()
    assert view["models"]["available"] is False
    assert view["models"]["entries"] == []
    assert "another-product" in view["models"]["reason"]

    with pytest.raises(ApiError) as caught:
        service.models()
    assert caught.value.status_code == 409
    assert "another-product" in caught.value.message

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    assert checks["agent.models"]["status"] == "unavailable"
    assert "another-product" in checks["agent.models"]["detail"]
