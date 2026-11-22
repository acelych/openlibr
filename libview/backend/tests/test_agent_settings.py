"""The LibView Agent boundary reads Agent-owned config, cache and contexts."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat

import pytest

from libview.admin import AgentChecksService
from libview.admin.agent import AgentSettingsService
from libview.admin.library import LibraryPathPolicy
from libview.admin.paths import PathSafety
from libview.monitor import ApiError
from openlibr.agent import (
    AgentConfigBuilder,
    Harness,
    HarnessProducts,
    ModelSpec,
    ModelConfig,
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
            Path(cfg.env.env_vals.get("PATH", os.environ["PATH"])) / "probe-tool",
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
    discoveries = 0

    def listModels(self):
        type(self).discoveries += 1
        return super().listModels()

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
        tmp_path / "agent",
        implementations=implementations,
        openLibrConfigPath=selectHarness(tmp_path, harness),
        environment={},
    )


def configured(tmp_path, harness=AgentSettingsHarness) -> AgentSettingsService:
    settings = service(tmp_path, harness=harness)
    AgentConfigBuilder.createFrom(
        settings.directory, {"provider_config": {}}, impl=harness,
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


def test_agent_view_uses_one_published_snapshot_for_values_and_revision(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    original = AgentConfigBuilder.loadFrom
    reads = []

    def load(root=None, *, impl=None):
        snapshot = original(root, impl=impl)
        reads.append(snapshot.revision)
        if len(reads) == 1:
            with monkeypatch.context() as patch:
                patch.setattr(AgentConfigBuilder, "loadFrom", original)
                AgentConfigBuilder.updateFrom(root, {"provider_config": {
                    "vendor": {"gateway": "https://example.test/v1", "api_key": "new", "models": []},
                }}, expectedRevision=snapshot.revision, impl=impl)
        return snapshot

    monkeypatch.setattr(AgentConfigBuilder, "loadFrom", load)
    view = settings.view()

    assert view["revision"] == "0"
    assert view["values"] == {"provider_config": {}, "revision": 0}
    assert reads == [0]
    assert original(settings.directory).revision == 1


def test_management_read_and_candidate_validation_do_not_build_or_discover(tmp_path, monkeypatch):
    settings = configured(tmp_path)
    business = Config.load(tmp_path / "openlibr" / "config.json")
    business.update({"model": "vendor/manual"})
    business.save()

    def forbidden(*args, **kwargs):
        pytest.fail("management requested a runtime build or model discovery")

    monkeypatch.setattr(AgentConfigBuilder, "build", forbidden)
    monkeypatch.setattr(AgentSettingsHarness, "listModels", forbidden)
    assert settings.view()["revision"] == "0"
    updated = settings.update({"revision": "0", "patch": {"provider_config": {
        "vendor": {"gateway": "https://example.test/v1", "api_key": "key", "models": []},
    }}})
    assert updated["revision"] == "1"
    assert updated["values"]["provider_config"]["vendor"]["api_key"] == "key"


def test_agent_update_rejects_revision_changed_after_form_was_read(tmp_path):
    settings = configured(tmp_path)
    form = settings.view()
    AgentConfigBuilder.updateFrom(settings.directory, {"provider_config": {
        "vendor": {"gateway": "https://example.test/v1", "api_key": "new", "models": []},
    }}, expectedRevision=0, impl=AgentSettingsHarness)

    with pytest.raises(ApiError) as error:
        settings.update({"revision": form["revision"], "patch": {"provider_config": {}}})
    assert error.value.status_code == 409
    current = settings.view()
    assert current["revision"] == "1"
    assert current["values"]["provider_config"]["vendor"]["api_key"] == "new"


@pytest.mark.parametrize("operation", ["create", "update"])
def test_publication_response_survives_unrelated_read_failures(tmp_path, monkeypatch, operation):
    settings = service(tmp_path)
    if operation == "update":
        settings.create({})

    def unavailable(*args, **kwargs):
        raise ApiError(500, "read failed")

    monkeypatch.setattr(settings, "contexts", unavailable)
    monkeypatch.setattr(ModelConfig, "requireFresh", unavailable)
    if operation == "create":
        result = settings.create({})
    else:
        result = settings.update({"revision": "0", "patch": {}})
    assert result["revision"] == ("0" if operation == "create" else "1")
    assert result["models"]["available"] is False
    assert result["contexts"] == []
    assert AgentConfigBuilder.loadFrom(settings.directory).revision == int(result["revision"])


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


def test_agent_layout_filenames_are_owned_by_builder(
    tmp_path, monkeypatch,
):
    monkeypatch.setattr(AgentConfigBuilder, "CONFIG_FILENAME", "agent.conf")
    monkeypatch.setattr(AgentConfigBuilder, "MODELS_FILENAME", "models.conf")
    monkeypatch.setattr(AgentConfigBuilder, "CONTEXTS_DIRECTORY", "contexts-custom")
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

    AgentConfigBuilder.createFrom(settings.directory, {"provider_config": {}}, impl=AgentSettingsHarness)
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
    assert "refresh" in configured["models"]["reason"].lower()
    assert (
        settings.directory / "config.json"
    ).read_text(encoding="utf-8") == "{decoy}"
    assert (
        settings.directory / "models.json"
    ).read_text(encoding="utf-8") == "{decoy}"


def test_default_agent_directory_position_is_owned_by_builder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = AgentSettingsService(environment={})

    assert settings.directory == tmp_path / ".agents" / "adapter"
    assert settings.configFile == (
        settings.directory / AgentConfigBuilder.CONFIG_FILENAME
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
    assert document["sourceRevision"] == 0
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
    assert service.models()["available"] is False

    service.refreshModels()
    ModelConfig.invalidate(service.modelsFile, harness=None)
    assert service.models()["available"] is False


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
        "revision": service.view()["revision"],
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
    assert service.load(impl=CustomSettingsHarness).harness.impl() is CustomSettingsHarness


def test_first_agent_create_failure_leaves_no_directory_or_lock(tmp_path):
    settings = service(tmp_path, harness=None)

    with pytest.raises(ApiError) as caught:
        settings.create({})

    assert caught.value.status_code == 422
    assert "harness" in caught.value.message.lower()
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

    monkeypatch.setattr(AgentConfigBuilder, "createFrom", fail)

    with pytest.raises(ApiError) as caught:
        settings.create({"provider_config": {
            "vendor": {
                "gateway": "https://example.test/v1",
                "api_key": "secret",
                "models": [{"name": "model"}],
            },
        }})

    assert caught.value.status_code == 500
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
    service = AgentSettingsService(tmp_path / "missing", environment={})

    view = service.view()

    assert view["exists"] is False
    assert view["harness"] is None
    assert not (tmp_path / "missing").exists()


def test_first_agent_configuration_is_created_through_builder(tmp_path):
    settings = service(tmp_path)
    assert settings.view()["exists"] is False

    AgentConfigBuilder.createFrom(settings.directory, {"provider_config": {}}, impl=AgentSettingsHarness)

    view = settings.view()
    assert view["exists"] is True
    assert view["harness"]["name"] == AgentSettingsHarness.name
    assert set(view["values"]) == {"provider_config", "revision"}
    assert view["revision"] == "0"
    assert view["values"]["revision"] == 0
    assert settings.configFile.is_file()


def serviceWithEnvironment(tmp_path, harness, environment):
    service = AgentSettingsService(
        tmp_path / "agent",
        implementations={harness.name: harness},
        openLibrConfigPath=selectHarness(tmp_path, harness),
        environment=environment,
    )
    AgentConfigBuilder.createFrom(service.directory, {"provider_config": {}}, impl=harness)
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
    tmp_path, monkeypatch,
):
    binDirectory = tmp_path / "bin"
    probeScript(binDirectory, "1.2.3")
    monkeypatch.setenv("PATH", str(binDirectory))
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
    assert "required Agent resource is missing" in result["detail"]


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
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "opencode"
    script.write_text(
        f"#!/bin/sh\nprintf '{version}\\n'\n", encoding="utf-8",
    )
    script.chmod(0o755)
    return script


@pytest.mark.parametrize("version", ["1.19.5", "1.19.10"])
def test_agent_checks_consume_a_supported_product_version(tmp_path, version, monkeypatch):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, version)
    monkeypatch.setenv("PATH", str(binDirectory))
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


def test_agent_checks_report_an_unsupported_product_version(tmp_path, monkeypatch):
    binDirectory = tmp_path / "bin"
    opencodeScript(binDirectory, "1.19.5")
    monkeypatch.setenv("PATH", str(binDirectory))
    service = serviceWithEnvironment(
        tmp_path, OpenCodeHarness, {"PATH": str(binDirectory)},
    )
    opencodeScript(binDirectory, "1.19.3")

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    result = checks[f"agent.{OpenCodeHarness.name}"]

    assert result["status"] == "unavailable"
    assert "Invalid Agent settings" in result["detail"]


@pytest.mark.parametrize("operation", ["create", "update"])
def test_duplicate_model_name_is_never_echoed(tmp_path, operation):
    settings = service(tmp_path)
    if operation == "update":
        settings.create({})
    providers = {"vendor": {"gateway": "https://example.test", "api_key": "key", "models": [{"name": "private-model-value"}, {"name": "private-model-value"}]}}
    with pytest.raises(ApiError) as caught:
        if operation == "create":
            settings.create({"provider_config": providers})
        else:
            settings.update({"revision": "0", "patch": {"provider_config": providers}})
    assert caught.value.status_code == 422
    assert "duplicate model" in caught.value.message.lower()
    assert "private-model-value" not in caught.value.message


def test_adapter_exception_is_not_exposed_by_checks_or_refresh(tmp_path, monkeypatch):
    settings = configured(tmp_path)

    def fail(*args, **kwargs):
        raise ValueError("adapter failed with credential unquoted-secret-value")

    monkeypatch.setattr(AgentSettingsHarness, "_validateFixedConfig", fail)
    checks = AgentChecksService(settings).view()
    assert "unquoted-secret-value" not in str(checks)
    with pytest.raises(ApiError) as caught:
        settings.refreshModels()
    assert "unquoted-secret-value" not in caught.value.message


def test_gateway_validation_keeps_actionable_fixed_message(tmp_path):
    settings = service(tmp_path)
    with pytest.raises(ApiError) as caught:
        settings.create({"provider_config": {"vendor": {"gateway": "invalid-private-value", "api_key": "key", "models": []}}})
    assert "gateway" in caught.value.message.lower()
    assert "invalid-private-value" not in caught.value.message


def test_discovery_error_does_not_echo_adapter_text(tmp_path, monkeypatch):
    settings = configured(tmp_path)

    def fail(*args, **kwargs):
        raise RuntimeError("gateway rejected unquoted-secret-value")

    monkeypatch.setattr(AgentSettingsHarness, "listModels", fail)
    with pytest.raises(ApiError) as caught:
        settings.refreshModels()
    assert caught.value.status_code == 502
    assert "discovery" in caught.value.message.lower()
    assert "unquoted-secret-value" not in caught.value.message


def test_agent_checks_validate_the_loaded_configuration_once(tmp_path):
    service = serviceWithEnvironment(tmp_path, CountingValidationHarness, {})
    CountingValidationHarness.validations = 0

    AgentChecksService(service).view()

    assert CountingValidationHarness.validations == 1


def test_model_refresh_uses_the_actual_environment(tmp_path):
    environment = {"MARKER": "value"}
    service = serviceWithEnvironment(tmp_path, ModelEnvironmentHarness, environment)

    service.models(refresh=True)

    assert ModelEnvironmentHarness.seen == {}


def test_model_refresh_validates_through_discovery_once(tmp_path):
    service = serviceWithEnvironment(tmp_path, CountingValidationHarness, {})
    CountingValidationHarness.validations = 0
    CountingValidationHarness.discoveries = 0

    service.models(refresh=True)

    assert CountingValidationHarness.validations == 2
    assert CountingValidationHarness.discoveries == 1


def test_late_model_refresh_reports_source_conflict(tmp_path, monkeypatch):
    settings = configured(tmp_path)

    def discover(harness):
        AgentConfigBuilder.updateFrom(
            settings.directory, {"provider_config": {}}, expectedRevision=0,
            impl=AgentSettingsHarness,
        )
        return [ModelSpec("vendor", "model")]

    monkeypatch.setattr(AgentSettingsHarness, "listModels", discover)
    with pytest.raises(ApiError) as caught:
        settings.refreshModels()
    assert caught.value.status_code == 409
    assert settings.models()["available"] is False


def test_foreign_model_cache_is_not_reported_as_available(tmp_path):
    service = configured(tmp_path)
    ModelConfig([ModelSpec("vendor", "model")], ModelConfig.timestamp(),
                harness="another-product", sourceRevision=0).save(service.modelsFile)

    view = service.view()
    assert view["models"]["available"] is False
    assert view["models"]["entries"] == []
    assert service.models()["available"] is False

    checks = {
        item["name"]: item
        for item in AgentChecksService(service).view()["checks"]
    }
    assert checks["agent.models"]["status"] == "unavailable"
    assert "refresh" in checks["agent.models"]["detail"].lower()


@pytest.mark.parametrize("read", ["models", "view"])
def test_cache_read_distinguishes_invalid_from_system_io(tmp_path, monkeypatch, read):
    settings = configured(tmp_path)
    settings.modelsFile.write_text("{invalid")
    result = getattr(settings, read)()
    assert (result if read == "models" else result["models"])["available"] is False
    settings.modelsFile.unlink()
    settings.modelsFile.mkdir()
    with pytest.raises(ApiError) as caught:
        getattr(settings, read)()
    assert caught.value.status_code == 500
    assert caught.value.message == "Model cache could not be read"
    original = Path.read_text
    def unreadable(path, *args, **kwargs):
        if path == settings.modelsFile:
            raise PermissionError("private path and secret")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", unreadable)
    with pytest.raises(ApiError) as caught:
        getattr(settings, read)()
    assert caught.value.status_code == 500
    assert caught.value.message == "Model cache could not be read"


@pytest.mark.parametrize("stage", ["construct", "discover", "close", "publish"])
def test_refresh_classifies_actual_failure_stage(tmp_path, monkeypatch, stage):
    settings = configured(tmp_path)
    closed = []
    original_close = AgentSettingsHarness.close
    def close(harness):
        closed.append(True)
        original_close(harness)
        if stage == "close":
            raise OSError("private close secret")
    def fail(*args, **kwargs):
        raise OSError("private model path secret")
    monkeypatch.setattr(AgentSettingsHarness, "close", close)
    if stage == "construct":
        monkeypatch.setattr(AgentSettingsHarness, "__init__", fail)
    elif stage == "discover":
        monkeypatch.setattr(AgentSettingsHarness, "listModels", fail)
    elif stage == "publish":
        monkeypatch.setattr(ModelConfig, "save", fail)
    with pytest.raises(ApiError) as caught:
        settings.refreshModels()
    assert caught.value.status_code == (500 if stage == "publish" else 502)
    assert caught.value.message == {
        "construct": "Model discovery failed",
        "discover": "Model discovery failed",
        "close": "Model discovery resource cleanup failed",
        "publish": "Model cache publication failed",
    }[stage]
    assert bool(closed) == (stage != "construct")


def test_update_receipt_survives_real_cache_read_io_failure(tmp_path):
    settings = configured(tmp_path)
    settings.modelsFile.mkdir()
    result = settings.update({"revision": "0", "patch": {}})
    assert result["revision"] == "1"
    assert result["models"]["available"] is False
    assert AgentConfigBuilder.loadFrom(settings.directory).revision == 1
