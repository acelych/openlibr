from __future__ import annotations

import hashlib
import json
import os
import fcntl
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from openlibr.agent import (
    AgentConfigBuilder,
    Harness,
    HarnessProducts,
    ModelEntry,
    ModelConfig,
    ModelSpec,
    ProviderConfig,
    ProviderEntry,
)
from openlibr.config import Config
from openlibr.logging import RunLog

from libview.admin.agent import AgentSettingsService
from libview.app import create_app
from libview.monitor import ApiError
from libview.runs import loadConfig
from .conftest import (
    buildContents, fileHashes, initLibraryGit, makeCheckpoint, writeConfig, writeLibrary,
)


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def isolatedHome(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OPENLIBR_AGENT_DIR", str(home / ".agents" / "adapter"))
    return home


class SelectorHarness(Harness):
    name = "selector-test"

    def listModels(self):
        return [ModelSpec("vendor", "gpt-5")]

    def execute(self) -> None:
        return None

    @classmethod
    def parseModel(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("model must be a nonempty string")
        text = value.strip()
        if "::" in text:
            provider, name = text.split("::", 1)
        elif "/" in text:
            provider, name = text.split("/", 1)
        else:
            raise ValueError("model must use provider/name")
        if not provider.strip() or not name.strip():
            raise ValueError("model must use provider/name")
        return ModelSpec(provider, name)

    @classmethod
    def modelSelector(cls, model: ModelSpec) -> str:
        return f"{model.provider}::{model.name}"

    @classmethod
    def formatModel(cls, model: ModelSpec) -> str:
        return f"{model.provider}@{model.name}"


def providerConfig(name="vendor", gateway="http://127.0.0.1:8080/v1"):
    return ProviderConfig({
        name: ProviderEntry(gateway, "secret", (ModelEntry("gpt-5"),)),
    })


def providerSections(provider: ProviderConfig | None) -> dict:
    if provider is None:
        return {"provider_config": {}}
    return {"provider_config": {
        name: {
            "gateway": entry.gateway,
            "api_key": entry.api_key,
            "models": [{"name": model.name} for model in entry.models],
        }
        for name, entry in provider.providers.items()
    }}


def writeAgent(
    tmp_path: Path,
    *,
    harness: str = "opencode",
    provider: ProviderConfig | None = None,
) -> AgentSettingsService:
    openLibrPath = tmp_path / "config.json"
    if openLibrPath.exists():
        openLibr = Config.load(openLibrPath)
        if openLibr.harness != harness:
            openLibr.update({"harness": harness})
            openLibr.save()
    settings = AgentSettingsService(openLibrConfigPath=openLibrPath)
    AgentConfigBuilder.createFrom(
        settings.directory, providerSections(provider),
        impl=HarnessProducts.mapping()[harness],
    )
    return settings


def saveModelHistory(settings, specs, harness):
    revision = AgentConfigBuilder.loadFrom(settings.directory).revision
    ModelConfig(specs, ModelConfig.timestamp(), harness=harness,
                sourceRevision=revision).save(settings.modelsFile)


def _settings(client: TestClient) -> dict:
    response = client.get("/api/admin/settings")
    assert response.status_code == 200, response.text
    return response.json()


def _agent(client: TestClient) -> dict:
    response = client.get("/api/admin/agent")
    assert response.status_code == 200, response.text
    return response.json()


def _revision(client: TestClient) -> str:
    revision = _settings(client)["revision"]
    assert isinstance(revision, str) and revision
    return revision


def test_model_cache_io_failure_reaches_http_as_sanitized_error(tmp_path, monkeypatch):
    products = HarnessProducts.mapping()
    products[SelectorHarness.name] = SelectorHarness
    monkeypatch.setattr(HarnessProducts, "_products", products)
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"harness": SelectorHarness.name})
    config.save()
    agent = writeAgent(tmp_path, harness=SelectorHarness.name)
    agent.modelsFile.mkdir()
    client = TestClient(create_app(config.configFile))
    for url in ("/api/admin/models", "/api/admin/agent"):
        response = client.get(url)
        assert response.status_code == 500
        assert response.json() == {"error": "Model cache could not be read"}
    def fail(*args, **kwargs):
        raise OSError("private gateway and model")
    monkeypatch.setattr(SelectorHarness, "listModels", fail)
    response = client.post("/api/admin/agent/models/refresh")
    assert response.status_code == 502
    assert response.json() == {"error": "Model discovery failed"}


def test_agent_and_openlibr_configuration_are_independent_files(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path, provider=providerConfig())
    openLibrBefore = config.configFile.read_bytes()

    client = TestClient(create_app(config.configFile))
    view = _agent(client)
    assert view["exists"] is True
    assert view["configPath"] == str(agent.configFile)
    assert view["values"]["provider_config"]["vendor"]["api_key"] == "secret"

    saved = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {"provider_config": {
            "vendor": {
                "gateway": "http://127.0.0.1:8080/v1",
                "api_key": "changed",
                "models": [{"name": "gpt-5"}],
            },
        }},
    })
    assert saved.status_code == 200, saved.text
    assert (
        saved.json()["values"]["provider_config"]["vendor"]["api_key"]
        == "changed"
    )
    agentDocument = json.loads(agent.configFile.read_text(encoding="utf-8"))
    assert agentDocument["provider_config"]["vendor"]["api_key"] == "changed"
    assert config.configFile.read_bytes() == openLibrBefore

    agentBefore = agent.configFile.read_bytes()
    openLibr = _settings(client)
    assert "agent" not in openLibr
    assert "harnesses" not in openLibr["values"]
    assert "defaultHarness" not in openLibr["values"]
    updated = client.put("/api/admin/settings", json={
        "revision": openLibr["revision"],
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["values"]["logging"]["level"] == "DEBUG"
    assert agent.configFile.read_bytes() == agentBefore


def test_agent_configuration_rejects_stale_revision_and_invalid_patches(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path, provider=providerConfig())
    client = TestClient(create_app(config.configFile))
    view = _agent(client)
    original = agent.configFile.read_bytes()

    stale = client.put("/api/admin/agent", json={
        "revision": str(int(view["revision"]) + 1),
        "patch": {"provider_config": {
            "vendor": {
                "gateway": "http://127.0.0.1:8080/v1",
                "api_key": "changed",
                "models": [{"name": "gpt-5"}],
            },
        }},
    })
    assert stale.status_code == 409
    assert agent.configFile.read_bytes() == original

    invalidProvider = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {"provider_config": {"vendor": {"api_key": "changed"}}},
    })
    assert invalidProvider.status_code == 422
    assert "gateway" in invalidProvider.text
    assert agent.configFile.read_bytes() == original

    unknown = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {"model": "openai/gpt-5"},
    })
    assert unknown.status_code == 400
    assert "patch" in unknown.text.lower()


def test_agent_configuration_save_validates_adapter_fields(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    client = TestClient(create_app(config.configFile))
    view = _agent(client)
    original = agent.configFile.read_bytes()

    rejected = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {"provider_config": {"vendor": {
            "gateway": "ftp://example.test/v1",
            "api_key": "secret",
        }}},
    })
    assert rejected.status_code == 422
    assert "gateway" in rejected.json()["error"]
    assert agent.configFile.read_bytes() == original

    invalidModel = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {"provider_config": {"vendor": {
            "gateway": "http://127.0.0.1:8080/v1",
            "api_key": "secret",
            "models": [{}],
        }}},
    })
    assert invalidModel.status_code == 422
    assert agent.configFile.read_bytes() == original


def test_agent_configuration_lock_conflicts_return_409(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    settings = AgentSettingsService()
    directory = settings.directory

    directory.mkdir(parents=True)
    with (directory / ".config.lock").open("a+") as lock, ThreadPoolExecutor() as pool:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = pool.submit(client.post, "/api/admin/agent", json={
            "provider_config": {
                "vendor": {
                    "gateway": "http://127.0.0.1:8080/v1",
                    "api_key": "secret",
                    "models": [{"name": "gpt-5"}],
                },
            },
        })
        try:
            created = pending.result(timeout=2)
        except TimeoutError:
            fcntl.flock(lock, fcntl.LOCK_UN)
            pending.result(timeout=10)
            pytest.fail("Builder publication blocks on the directory lock instead of returning 409")

    assert created.status_code == 409
    assert "another writer" in created.json()["error"]
    assert not settings.configFile.exists()

    agent = writeAgent(tmp_path)
    view = _agent(client)
    original = agent.configFile.read_bytes()

    with (agent.directory / ".config.lock").open("a+") as lock, ThreadPoolExecutor() as pool:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = pool.submit(client.put, "/api/admin/agent", json={
            "revision": view["revision"],
            "patch": {"provider_config": {
                "vendor": {
                    "gateway": "http://127.0.0.1:8080/v1",
                    "api_key": "changed",
                    "models": [{"name": "gpt-5"}],
                },
            }},
        })
        try:
            updated = pending.result(timeout=2)
        except TimeoutError:
            fcntl.flock(lock, fcntl.LOCK_UN)
            pending.result(timeout=10)
            pytest.fail("Builder publication blocks on the directory lock instead of returning 409")

    assert updated.status_code == 409
    assert "another writer" in updated.json()["error"]
    assert agent.configFile.read_bytes() == original


def test_missing_agent_configuration_can_be_created_explicitly(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    assert _agent(client)["exists"] is False

    created = client.post("/api/admin/agent", json={
        "provider_config": {"vendor": {
            "gateway": "http://127.0.0.1:8080/v1",
            "api_key": "secret",
            "models": [{"name": "gpt-5"}],
        }},
    })
    assert created.status_code == 200, created.text
    view = created.json()
    assert view["exists"] is True
    assert view["harness"]["name"] == "opencode"
    assert view["values"]["provider_config"]["vendor"]["api_key"] == "secret"

    settings = AgentSettingsService()
    document = json.loads(settings.configFile.read_text(encoding="utf-8"))
    assert set(document) == {"provider_config", "revision"}
    assert view["revision"] == "0"
    assert document["revision"] == 0
    assert document["provider_config"]["vendor"]["gateway"] == (
        "http://127.0.0.1:8080/v1"
    )

    duplicate = client.post("/api/admin/agent", json={
        "provider_config": {},
    })
    assert duplicate.status_code == 409


def test_agent_view_exposes_provider_values_and_field_notes(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    writeAgent(
        tmp_path,
        provider=providerConfig(),
    )
    client = TestClient(create_app(config.configFile))

    view = _agent(client)

    assert view["harness"] == {"name": "opencode"}
    assert view["values"]["provider_config"]["vendor"] == {
        "gateway": "http://127.0.0.1:8080/v1",
        "api_key": "secret",
        "models": [{"name": "gpt-5"}],
    }
    assert view["fieldNotes"]["provider_config"]
    assert view["fieldNotes"]["provider_config.*.gateway"]
    assert view["fieldNotes"]["provider_config.*.api_key"]


def test_agent_provider_update_must_match_the_openlibr_default_model(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"model": "vendor/gpt-5"})
    config.save()
    agent = writeAgent(tmp_path, provider=providerConfig())
    client = TestClient(create_app(config.configFile))
    view = _agent(client)
    original = agent.configFile.read_bytes()

    rejected = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {
            "provider_config": {
                "other": {
                    "gateway": "http://127.0.0.1:9090/v1",
                    "api_key": "secret",
                    "models": [{"name": "gpt-5"}],
                },
            },
        },
    })
    assert rejected.status_code == 422
    assert "provider" in rejected.json()["error"].lower()
    assert agent.configFile.read_bytes() == original

    saved = client.put("/api/admin/agent", json={
        "revision": view["revision"],
        "patch": {
            "provider_config": {
                "vendor": {
                    "gateway": "http://127.0.0.1:9090/v1",
                    "api_key": "secret",
                    "models": [{"name": "gpt-5"}],
                },
            },
        },
    })
    assert saved.status_code == 200, saved.text
    assert (
        saved.json()["values"]["provider_config"]["vendor"]["gateway"]
        == "http://127.0.0.1:9090/v1"
    )


def test_agent_configuration_creation_fails_closed_without_writing(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"harness": None})
    config.save()
    client = TestClient(create_app(config.configFile))
    settings = AgentSettingsService()

    missingHarness = client.post("/api/admin/agent", json={})
    assert missingHarness.status_code == 422
    assert "harness" in missingHarness.json()["error"].lower()
    assert not settings.configFile.exists()

    config.update({"harness": "native"})
    config.save()
    nativeWithoutProvider = client.post("/api/admin/agent", json={})
    assert nativeWithoutProvider.status_code == 422
    assert "provider" in nativeWithoutProvider.json()["error"]
    assert not settings.configFile.exists()

    invalidProvider = client.post("/api/admin/agent", json={
        "provider_config": {"vendor": {
            "gateway": "ftp://example.test/v1",
            "api_key": "secret",
        }},
    })
    assert invalidProvider.status_code == 422
    assert "gateway" in invalidProvider.json()["error"]
    assert not settings.configFile.exists()


def test_agent_creation_must_match_the_openlibr_default_model(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"model": "vendor/gpt-5"})
    config.save()
    client = TestClient(create_app(config.configFile))
    settings = AgentSettingsService()

    rejected = client.post("/api/admin/agent", json={
        "provider_config": {
            "other": {
                "gateway": "http://127.0.0.1:9090/v1",
                "api_key": "secret",
                "models": [{"name": "gpt-5"}],
            },
        },
    })
    assert rejected.status_code == 422
    assert "provider" in rejected.json()["error"].lower()
    assert not settings.configFile.exists()


def test_agent_model_cache_display_refresh_and_stale(tmp_path, monkeypatch):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    client = TestClient(create_app(config.configFile))

    missing = client.get("/api/admin/models")
    assert missing.status_code == 200
    assert missing.json()["available"] is False
    assert missing.json()["entries"] == []

    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness="opencode",
    )
    cached = client.get("/api/admin/models")
    assert cached.status_code == 200, cached.text
    assert cached.json()["models"] == ["openai/gpt-5"]
    assert cached.json()["entries"] == [{
        "selector": "openai/gpt-5",
        "label": "openai/gpt-5",
        "provider": "openai",
        "name": "gpt-5",
        "reasoning": None,
        "contextWindow": None,
    }]
    assert cached.json()["stale"] is False
    assert cached.json()["harness"] == "opencode"

    ModelConfig.invalidate(agent.modelsFile, harness=None)
    stale = client.get("/api/admin/models")
    assert stale.status_code == 200
    assert stale.json()["available"] is False

    from openlibr.agent.harness.entry import OpenCodeHarness
    monkeypatch.setattr(
        OpenCodeHarness, "listModels",
        lambda self: [ModelSpec("openai", "gpt-6")],
    )
    refreshed = client.post("/api/admin/agent/models/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["models"] == ["openai/gpt-6"]
    assert refreshed.json()["stale"] is False
    document = json.loads(agent.modelsFile.read_text(encoding="utf-8"))
    assert document["models"][0]["name"] == "gpt-6"
    assert document["sourceRevision"] == 0
    assert document["harness"] == "opencode"
    assert "api_key" not in json.dumps(document).lower()


def test_current_default_model_need_not_be_in_the_fresh_cache(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"model": "vendor/old"})
    config.save()
    agent = writeAgent(tmp_path, provider=providerConfig())
    saveModelHistory(agent,
        [ModelSpec("vendor", "gpt-5")], harness="opencode",
    )
    client = TestClient(create_app(config.configFile))

    view = _agent(client)
    assert view["models"]["available"] is True
    assert "runtime" in view["models"]["reason"].lower()

    checks = {
        item["name"]: item
        for item in client.get("/api/admin/agent/checks").json()["checks"]
    }
    assert checks["agent.models"]["status"] == "ready"

    candidates = client.get("/api/admin/models")
    assert candidates.status_code == 200, candidates.text
    assert [entry["selector"] for entry in candidates.json()["entries"]] == [
        "vendor/gpt-5",
    ]

    switched = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "vendor/gpt-5"},
    })
    assert switched.status_code == 200, switched.text
    assert _agent(client)["models"]["available"] is True


def test_invalid_current_model_can_be_cleared_and_does_not_block_saves(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"model": "vendor/old"})
    config.save()
    agent = writeAgent(tmp_path, provider=providerConfig())
    saveModelHistory(agent,
        [ModelSpec("vendor", "gpt-5")], harness="opencode",
    )
    client = TestClient(create_app(config.configFile))

    unrelated = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert unrelated.status_code == 200, unrelated.text

    cleared = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": None},
    })
    assert cleared.status_code == 200, cleared.text
    assert _agent(client)["models"]["available"] is True


def test_foreign_agent_model_cache_is_not_exposed(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness="native",
    )
    client = TestClient(create_app(config.configFile))

    view = _agent(client)
    assert view["models"]["available"] is False
    assert view["models"]["entries"] == []
    assert "refresh" in view["models"]["reason"].lower()

    models = client.get("/api/admin/models")
    assert models.status_code == 200
    assert models.json()["available"] is False

    checks = {
        item["name"]: item
        for item in client.get("/api/admin/agent/checks").json()["checks"]
    }
    assert checks["agent.models"]["status"] == "unavailable"
    assert "refresh" in checks["agent.models"]["detail"].lower()


def test_corrupt_agent_model_cache_does_not_block_openlibr_saves(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    agent.modelsFile.write_text("{broken", encoding="utf-8")
    client = TestClient(create_app(config.configFile))

    rejected = client.get("/api/admin/models")
    assert rejected.status_code == 200
    assert rejected.json()["available"] is False

    saved = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["values"]["logging"]["level"] == "DEBUG"
    document = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert document["logging"]["level"] == "DEBUG"
    assert agent.modelsFile.read_text(encoding="utf-8") == "{broken"

    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness="opencode",
    )
    selected = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert selected.status_code == 200, selected.text
    agent.modelsFile.write_text("{broken", encoding="utf-8")

    logging = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert logging.status_code == 200, logging.text
    assert logging.json()["values"]["model"] == "openai/gpt-5"
    assert logging.json()["values"]["logging"]["level"] == "DEBUG"

    target = tmp_path / "other-library"
    paths = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"paths": {"library": str(target)}},
    })
    assert paths.status_code == 200, paths.text
    assert paths.json()["values"]["paths"]["library"] == str(target)
    assert agent.modelsFile.read_text(encoding="utf-8") == "{broken"


def test_openlibr_model_selection_accepts_manual_model_without_cache(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    client = TestClient(create_app(config.configFile))
    agentBefore = agent.configFile.read_bytes()

    missing = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert missing.status_code == 200, missing.text
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["model"] == "openai/gpt-5"

    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness="opencode",
    )
    saved = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["values"]["model"] == "openai/gpt-5"
    document = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert document["model"] == "openai/gpt-5"
    assert agent.configFile.read_bytes() == agentBefore

    unknown = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-6"},
    })
    assert unknown.status_code == 200, unknown.text

    rejected = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "bare-model"},
    })
    assert rejected.status_code == 422
    assert "Invalid model" in rejected.json()["error"]


def test_openlibr_default_model_requires_the_adapter_selector(tmp_path, monkeypatch):
    products = HarnessProducts.mapping()
    products[SelectorHarness.name] = SelectorHarness
    monkeypatch.setattr(HarnessProducts, "_products", products)
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"harness": SelectorHarness.name})
    config.save()
    agent = writeAgent(tmp_path, harness=SelectorHarness.name)
    saveModelHistory(agent,
        [ModelSpec("vendor", "gpt-5")], harness=SelectorHarness.name,
    )
    client = TestClient(create_app(config.configFile))

    label = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "vendor/gpt-5"},
    })
    assert label.status_code == 200, label.text

    selector = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "vendor::gpt-5"},
    })
    assert selector.status_code == 200, selector.text
    assert selector.json()["values"]["model"] == "vendor::gpt-5"
    assert (
        json.loads(config.configFile.read_text(encoding="utf-8"))["model"]
        == "vendor::gpt-5"
    )


def test_openlibr_model_selection_requires_the_configured_agent_provider(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path, provider=providerConfig())
    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5"), ModelSpec("vendor", "gpt-5")],
        harness="opencode",
    )
    client = TestClient(create_app(config.configFile))

    mismatch = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert mismatch.status_code == 422
    assert "provider" in mismatch.json()["error"].lower()
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["model"] is None

    saved = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "vendor/gpt-5"},
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["values"]["model"] == "vendor/gpt-5"


def test_openlibr_model_selection_requires_a_native_provider_identity(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(
        tmp_path,
        harness="native",
        provider=providerConfig("native"),
    )
    document = json.loads(agent.configFile.read_text(encoding="utf-8"))
    document["provider_config"]["vendor"] = document["provider_config"].pop(
        "native",
    )
    agent.configFile.write_text(json.dumps(document), encoding="utf-8")
    client = TestClient(create_app(config.configFile))

    rejected = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "gpt-5"},
    })
    assert rejected.status_code == 422
    assert "Invalid model" in rejected.json()["error"]
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["model"] is None
    assert agent.modelsFile.exists() is False


@pytest.mark.parametrize(
    "cacheHarness, invalidate",
    [
        ("opencode", True),
        ("native", False),
    ],
    ids=["stale", "foreign"],
)
def test_openlibr_model_selection_accepts_unusable_model_cache(
    tmp_path, cacheHarness, invalidate,
):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness=cacheHarness,
    )
    if invalidate:
        ModelConfig.invalidate(agent.modelsFile, harness=None)
    client = TestClient(create_app(config.configFile))

    rejected = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert rejected.status_code == 200, rejected.text
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["model"] == "openai/gpt-5"


def test_openlibr_model_selection_requires_agent_configuration(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    rejected = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert rejected.status_code == 422
    assert "Invalid model" in rejected.json()["error"]
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["model"] is None


def test_openlibr_model_saves_require_a_valid_agent_configuration(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    document = json.loads(agent.configFile.read_text(encoding="utf-8"))
    document["provider_config"] = {"vendor": {
        "gateway": "ftp://example.test/v1",
        "api_key": "secret",
    }}
    agent.configFile.write_text(json.dumps(document), encoding="utf-8")
    client = TestClient(create_app(config.configFile))
    before = config.configFile.read_bytes()

    model = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"model": "openai/gpt-5"},
    })
    assert model.status_code == 422
    assert "Invalid model" in model.json()["error"]
    assert config.configFile.read_bytes() == before

    target = tmp_path / "new-library"
    library = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"paths": {"library": str(target)}},
    })
    assert library.status_code == 200, library.text
    assert library.json()["values"]["paths"]["library"] == str(target)
    assert not target.exists()


def test_missing_config_settings_do_not_create_files(tmp_path):
    path = tmp_path / "nested" / "config.json"
    client = TestClient(create_app(path))
    payload = _settings(client)
    assert payload["configPath"] == str(path.resolve())
    assert payload["exists"] is False
    assert payload["revision"] is None
    assert payload["writable"] is True
    assert payload["blockedReason"] is None
    assert payload["library"]["exists"] is False
    assert payload["values"]["model"] is None
    assert "harnesses" not in payload["values"]
    assert "agent" not in payload
    assert not path.exists()
    assert not path.parent.exists()

    agentView = _agent(client)
    assert agentView["exists"] is False
    assert agentView["harness"] is None
    assert agentView["models"]["available"] is False
    assert agentView["values"] is None


def test_missing_agent_view_reports_the_openlibr_harness(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    config.update({"harness": "native"})
    config.save()
    client = TestClient(create_app(config.configFile))

    view = _agent(client)

    assert view["exists"] is False
    assert view["harness"] == {"name": "native"}
    assert view["values"] is None


def test_create_config_only_once_and_require_null_revision(tmp_path):
    client = TestClient(create_app(tmp_path / "config.json"))
    created = client.post("/api/admin/config", json={"revision": None})
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["exists"] is True
    assert payload["revision"]
    assert (tmp_path / "config.json").exists()
    repeated = client.post("/api/admin/config", json={"revision": None})
    assert repeated.status_code == 409
    invalid = client.post("/api/admin/config", json={"revision": "abc"})
    assert invalid.status_code == 400
    unknown = client.post("/api/admin/config", json={"revision": None, "path": "/tmp/x"})
    assert unknown.status_code == 400
    assert not (tmp_path / "x").exists()


def test_settings_put_merges_fields_and_rejects_stale_or_agent_owned_values(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    before = _settings(client)

    response = client.put("/api/admin/settings", json={
        "revision": before["revision"],
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["values"]["logging"]["level"] == "DEBUG"
    assert updated["revision"] != before["revision"]

    stale = client.put("/api/admin/settings", json={
        "revision": before["revision"],
        "patch": {"logging": {"level": "ERROR"}},
    })
    assert stale.status_code == 409

    for patch in (
        {"harnesses": {"opencode": {"model": "openai/gpt-5"}}},
        {"defaultHarness": "opencode"},
        {"environment": {"common": {"PLAIN": "value"}}},
        {"executionEnvironment": {"mode": "host"}},
        {"paths": {"opencodeConfig": "/tmp/opencode.json"}},
    ):
        response = client.put("/api/admin/settings", json={
            "revision": updated["revision"],
            "patch": patch,
        })
        assert response.status_code == 400, (patch, response.text)
        assert (
            "Unsupported" in response.text
            or "editable" in response.text
        )


def test_external_config_edit_conflicts_without_overwrite(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    values = json.loads(config.configFile.read_text(encoding="utf-8"))
    values["logging"]["level"] = "ERROR"
    config.configFile.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    response = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert response.status_code == 409
    saved = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert saved["logging"]["level"] == "ERROR"


def test_settings_put_rejects_retained_checkpoint_and_active_lock(tmp_path):
    library = tmp_path / "library"
    before, after, _tagId, _expIds = buildContents()
    writeLibrary(library, before)
    config = writeConfig(tmp_path, library)
    makeCheckpoint(tmp_path, config, after, before)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["library"]["checkpointPresent"] is True
    assert payload["writable"] is False
    assert "checkpoint" in payload["blockedReason"].lower()
    blocked = client.put("/api/admin/settings", json={
        "revision": payload["revision"],
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert blocked.status_code == 409

    clean = writeConfig(tmp_path / "clean", tmp_path / "clean-library")
    client = TestClient(create_app(clean.configFile))
    revision = _revision(client)
    run = RunLog.open(clean, "add")
    with run:
        locked = client.put("/api/admin/settings", json={
            "revision": revision,
            "patch": {"logging": {"level": "DEBUG"}},
        })
        assert locked.status_code == 409


def test_initialize_library_returns_core_result_and_settings(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    response = client.post("/api/admin/library/initialize", json={"revision": revision})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["path"] == str(tmp_path / "library")
    assert payload["status"] == "initialized"
    assert payload["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert payload["git"] is False
    assert payload["settings"]["library"]["exists"] is True
    assert payload["settings"]["library"]["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert payload["settings"]["library"]["git"] is False
    assert (tmp_path / "library" / "tag.jsonl").is_file()
    repeated = client.post(
        "/api/admin/library/initialize", json={"revision": payload["settings"]["revision"]},
    )
    assert repeated.status_code == 409
    unknown = client.post("/api/admin/library/initialize", json={
        "revision": payload["settings"]["revision"], "path": "/tmp/other",
    })
    assert unknown.status_code == 400


def test_reset_library_requires_exact_confirmation_and_keeps_other_resources(tmp_path):
    library = tmp_path / "library"
    before, _after, _tagId, _expIds = buildContents()
    writeLibrary(library, before)
    initLibraryGit(library)
    config = writeConfig(tmp_path, library)
    logs = tmp_path / "logs"
    logs.mkdir()
    marker = logs / "run.log"
    marker.write_text("kept\n", encoding="utf-8")
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)

    wrong = client.post("/api/admin/library/reset", json={
        "revision": revision, "confirmation": str(tmp_path / "other"),
    })
    assert wrong.status_code == 400
    assert (library / "tag.jsonl").read_text(encoding="utf-8") == before["tag.jsonl"]

    pathField = client.post("/api/admin/library/reset", json={
        "revision": revision,
        "confirmation": str(library),
        "path": str(library),
    })
    assert pathField.status_code == 400

    response = client.post("/api/admin/library/reset", json={
        "revision": revision, "confirmation": str(library),
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "reset"
    assert payload["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert payload["git"] is False
    assert not (library / ".git").exists()
    assert (library / "tag.jsonl").read_text(encoding="utf-8") == ""
    assert config.configFile.is_file()
    assert marker.read_text(encoding="utf-8") == "kept\n"


def test_config_write_switches_library_and_expires_old_snapshots(tmp_path):
    libraryA = tmp_path / "library-a"
    before, _after, _tagId, _expIds = buildContents()
    writeLibrary(libraryA, before)
    config = writeConfig(tmp_path, libraryA)
    client = TestClient(create_app(config.configFile))
    overview = client.get("/api/overview").json()
    oldSnapshot = overview["snapshotId"]
    assert oldSnapshot
    assert overview["counts"] == {"facts": 1, "derived": 1, "tags": 1}
    revision = _revision(client)
    libraryB = tmp_path / "library-b"
    response = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"paths": {"library": str(libraryB)}},
    })
    assert response.status_code == 200, response.text
    assert response.json()["library"]["path"] == str(libraryB.resolve())
    expired = client.get("/api/graph", params={"snapshot": oldSnapshot})
    assert expired.status_code == 409
    newOverview = client.get("/api/overview").json()
    assert newOverview["snapshotId"] != oldSnapshot
    assert newOverview["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert not libraryB.exists()


@pytest.mark.parametrize("resource", ["config", "logs", "agent"])
def test_library_path_change_rejects_unsafe_resources(tmp_path, resource):
    library = tmp_path / "library"
    writeLibrary(library, {})
    config = writeConfig(tmp_path, library)
    agent = writeAgent(tmp_path)
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    client = TestClient(create_app(config.configFile))
    target = {
        "config": config.configFile,
        "logs": logs,
        "agent": agent.directory,
    }[resource]

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"paths": {"library": str(target)}},
    })

    assert response.status_code == 400, (resource, response.text)


def test_library_path_change_rejects_symlinked_target(tmp_path):
    library = tmp_path / "library"
    writeLibrary(library, {})
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)

    symlink = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"paths": {"library": str(link)}},
    })

    assert symlink.status_code == 400


def test_application_and_agent_checks_have_independent_endpoints(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    writeAgent(tmp_path)
    client = TestClient(create_app(config.configFile))

    application = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert application["python"]["status"] == "ready"
    assert application["git"]["status"] in {"ready", "missing", "unavailable"}
    assert application["path.library"]["status"] == "ready"
    assert not any(name.startswith("agent.") for name in application)
    assert "agent" not in application
    assert "executionEnvironment" not in application

    payload = client.get("/api/admin/agent/checks")
    assert payload.status_code == 200, payload.text
    agentChecks = {item["name"]: item for item in payload.json()["checks"]}
    assert agentChecks["agent.models"]["status"] == "missing"
    assert "path.library" not in agentChecks
    agent = agentChecks["agent.opencode"]
    if agent["status"] == "ready":
        assert "no model request" in agent["detail"]
    assert all(
        item["status"] in {"ready", "missing", "unsupported", "unavailable"}
        for item in payload.json()["checks"]
    )


def test_agent_checks_report_missing_and_invalid_agent_configuration(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/agent/checks").json()["checks"]
    }
    assert checks["agent"]["status"] == "missing"

    settings = AgentSettingsService()
    settings.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    settings.configFile.write_text("{broken", encoding="utf-8")
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/agent/checks").json()["checks"]
    }
    assert checks["agent"]["status"] == "unavailable"


def test_agent_view_reports_invalid_documents_but_not_io_failures(tmp_path, monkeypatch):
    config = writeConfig(tmp_path, tmp_path / "library")
    agent = writeAgent(tmp_path)
    client = TestClient(create_app(config.configFile))
    agent.configFile.write_text("{broken", encoding="utf-8")

    invalid = client.get("/api/admin/agent")
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["exists"] is True
    assert invalid.json()["problem"]
    assert invalid.json()["values"] is None

    def fail(*, impl=None):
        raise ApiError(500, "Agent configuration could not be read")

    monkeypatch.setattr(
        client.app.state.agentAdmin, "load", fail,
    )
    unavailable = client.get("/api/admin/agent")
    assert unavailable.status_code == 500
    assert "could not be read" in unavailable.json()["error"]


def test_agent_configuration_save_is_refused_when_the_file_is_missing(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    response = client.put("/api/admin/agent", json={
        "revision": "0",
        "patch": {"provider_config": {}},
    })
    assert response.status_code == 409
    assert "does not exist" in response.json()["error"]
    assert not AgentSettingsService().configFile.exists()


def test_null_library_keeps_runtime_writes_available_and_creates_no_library(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = None
    config = Config(tmp_path / "config.json", values)
    config.save()
    agent = writeAgent(tmp_path)
    saveModelHistory(agent,
        [ModelSpec("openai", "gpt-5")], harness="opencode",
    )
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["writable"] is True
    assert payload["blockedReason"] is None
    assert payload["library"]["writable"] is False
    assert "library" in payload["library"]["blockedReason"].lower()

    for patch in (
        {"model": "openai/gpt-5"},
        {"logging": {"level": "DEBUG"}},
        {"paths": {"workspace": str(tmp_path / "work")}},
    ):
        revision = _revision(client)
        response = client.put("/api/admin/settings", json={"revision": revision, "patch": patch})
        assert response.status_code == 200, (patch, response.text)
        assert response.json()["library"]["writable"] is False
    assert _settings(client)["values"]["paths"]["library"] is None
    assert not (tmp_path / "library").exists()


def test_unsafe_library_does_not_block_runtime_writes_or_safe_path_repair(tmp_path):
    oldLibrary = tmp_path / "foreign" / "library"
    oldLibrary.mkdir(parents=True)
    (oldLibrary / "keep.txt").write_text("keep\n", encoding="utf-8")
    config = writeConfig(tmp_path / "foreign", oldLibrary)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["writable"] is True
    assert payload["blockedReason"] is None
    assert payload["library"]["writable"] is False
    assert "outside" in payload["library"]["blockedReason"]

    revision = _revision(client)
    runtime = client.put("/api/admin/settings", json={
        "revision": revision, "patch": {"logging": {"level": "DEBUG"}},
    })
    assert runtime.status_code == 200, runtime.text

    newLibrary = tmp_path / "foreign" / "new-library"
    revision = _revision(client)
    switched = client.put("/api/admin/settings", json={
        "revision": revision, "patch": {"paths": {"library": str(newLibrary)}},
    })
    assert switched.status_code == 200, switched.text
    assert switched.json()["library"]["path"] == str(newLibrary.resolve())
    assert switched.json()["library"]["writable"] is True
    assert (oldLibrary / "keep.txt").read_text(encoding="utf-8") == "keep\n"
    assert not newLibrary.exists()

    real = tmp_path / "link-real" / "library"
    real.mkdir(parents=True)
    (real / "keep.txt").write_text("keep\n", encoding="utf-8")
    link = tmp_path / "link-real" / "library-link"
    link.symlink_to(real, target_is_directory=True)
    linked = writeConfig(tmp_path / "link-real", link)
    linkedClient = TestClient(create_app(linked.configFile))
    linkedPayload = _settings(linkedClient)
    assert linkedPayload["writable"] is True
    assert linkedPayload["blockedReason"] is None
    assert linkedPayload["library"]["writable"] is False
    assert "symlink" in linkedPayload["library"]["blockedReason"].lower()

    safe = tmp_path / "link-real" / "safe-library"
    repaired = linkedClient.put("/api/admin/settings", json={
        "revision": linkedPayload["revision"],
        "patch": {"paths": {"library": str(safe)}},
    })
    assert repaired.status_code == 200, repaired.text
    assert repaired.json()["library"]["writable"] is True
    assert (real / "keep.txt").read_text(encoding="utf-8") == "keep\n"
    assert link.is_symlink()


def test_library_operations_still_need_a_configured_library(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = None
    config = Config(tmp_path / "config.json", values)
    config.save()
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    initialized = client.post(
        "/api/admin/library/initialize", json={"revision": revision},
    )
    assert initialized.status_code == 422
    reset = client.post("/api/admin/library/reset", json={
        "revision": revision, "confirmation": "library",
    })
    assert reset.status_code == 422


def test_existing_library_cannot_be_cleared_to_null(tmp_path):
    library = tmp_path / "library"
    writeLibrary(library, {})
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    cleared = client.put("/api/admin/settings", json={
        "revision": payload["revision"], "patch": {"paths": {"library": None}},
    })
    assert cleared.status_code == 422
    assert _settings(client)["values"]["paths"]["library"] == str(library)


def test_symlink_alias_of_current_library_is_rejected_without_changing_config(tmp_path):
    library = tmp_path / "library"
    writeLibrary(library, {})
    config = writeConfig(tmp_path, library)
    alias = tmp_path / "library-alias"
    alias.symlink_to(library, target_is_directory=True)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["values"]["paths"]["library"] == str(library)

    response = client.put("/api/admin/settings", json={
        "revision": payload["revision"],
        "patch": {"paths": {"library": str(alias)}},
    })
    assert response.status_code == 400
    assert "symlink" in response.json()["error"].lower()
    saved = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert saved["paths"]["library"] == str(library)
    assert _settings(client)["values"]["paths"]["library"] == str(library)


def test_writes_require_json_and_same_origin(tmp_path):
    client = TestClient(create_app(tmp_path / "config.json"))
    cross = client.post(
        "/api/admin/config", json={"revision": None},
        headers={"Origin": "http://evil.example"},
    )
    assert cross.status_code == 403
    fetch = client.post(
        "/api/admin/config", json={"revision": None},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert fetch.status_code == 403
    scheme = client.post(
        "/api/admin/config", json={"revision": None},
        headers={"Origin": "https://testserver"},
    )
    assert scheme.status_code == 403
    notJson = client.post(
        "/api/admin/config", content=b"{}",
        headers={"Content-Type": "text/plain"},
    )
    assert notJson.status_code == 415
    same = client.post(
        "/api/admin/config", json={"revision": None},
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert same.status_code == 200, same.text


def test_symlink_ancestor_library_is_rejected_without_modification(tmp_path):
    real = tmp_path / "real"
    library = real / "library"
    before, _after, _tagId, _expIds = buildContents()
    writeLibrary(library, before)
    initLibraryGit(library)
    link = tmp_path / "linked-parent"
    link.symlink_to(real, target_is_directory=True)

    values = Config.defaults()
    values["paths"]["library"] = str(link / "library")
    config = Config(tmp_path / "config.json", values)
    config.save()
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    assert _settings(client)["revision"] == revision

    beforeHashes = fileHashes(library)
    initialize = client.post(
        "/api/admin/library/initialize", json={"revision": revision},
    )
    assert initialize.status_code == 400
    reset = client.post("/api/admin/library/reset", json={
        "revision": revision, "confirmation": str(library),
    })
    assert reset.status_code == 400
    assert fileHashes(library) == beforeHashes
    assert (library / "tag.jsonl").read_text(encoding="utf-8") == before["tag.jsonl"]


def test_settings_revision_stays_bound_to_the_parsed_bytes(tmp_path, monkeypatch):
    config = writeConfig(tmp_path, tmp_path / "library")
    oldBytes = config.configFile.read_bytes()
    oldRevision = hashlib.sha256(oldBytes).hexdigest()
    app = create_app(config.configFile)
    client = TestClient(app)
    assert _settings(client)["revision"] == oldRevision

    oldBinding = app.state.monitor.binding()
    values = json.loads(oldBytes.decode("utf-8"))
    values["logging"]["level"] = "ERROR"
    newBytes = (json.dumps(values, indent=2) + "\n").encode("utf-8")
    config.configFile.write_bytes(newBytes)
    newRevision = hashlib.sha256(newBytes).hexdigest()
    assert newRevision != oldRevision

    monkeypatch.setattr(app.state.monitor, "binding", lambda: oldBinding)
    stale = _settings(client)
    assert stale["revision"] == oldRevision
    assert stale["revision"] != newRevision
    assert stale["values"]["logging"]["level"] == "INFO"

    conflict = client.put("/api/admin/settings", json={
        "revision": newRevision,
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert conflict.status_code == 409
    assert json.loads(config.configFile.read_text(encoding="utf-8"))["logging"]["level"] == "ERROR"

    refreshed = loadConfig(config.configFile)
    assert refreshed.sourceRevision == newRevision
    assert refreshed.config.getLoggingSettings()["level"] == "ERROR"


def test_invalid_config_and_patch_errors_do_not_reflect_values(tmp_path):
    malformed = '{"secret": "S3CR3T-IN-FILE"'
    malformedPath = tmp_path / "malformed" / "config.json"
    malformedPath.parent.mkdir()
    malformedPath.write_text(malformed, encoding="utf-8")
    malformedClient = TestClient(create_app(malformedPath))
    for response in (
        malformedClient.get("/api/admin/settings"),
        malformedClient.get("/api/admin/checks"),
        malformedClient.get("/api/admin/models"),
    ):
        assert response.status_code == 422
        assert "S3CR3T-IN-FILE" not in response.text
    created = malformedClient.post("/api/admin/config", json={"revision": None})
    assert created.status_code == 409
    assert malformedPath.read_text(encoding="utf-8") == malformed

    secret = "S3CR3T-VALID-JSON-VALUE"
    values = Config.defaults()
    values["logging"]["level"] = secret
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    client = TestClient(create_app(path))
    for response in (
        client.get("/api/admin/settings"),
        client.get("/api/admin/checks"),
        client.get("/api/admin/models"),
    ):
        assert response.status_code == 422
        assert secret not in response.text
    assert path.read_text(encoding="utf-8") == json.dumps(values)

    config = writeConfig(tmp_path / "valid", tmp_path / "valid" / "library")
    writeAgent(tmp_path / "valid")
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    patchSecret = "S3CR3T-PATCH-VALUE"
    for patch in (
        {"logging": {"level": patchSecret}},
        {"model": patchSecret},
    ):
        response = client.put("/api/admin/settings", json={
            "revision": revision, "patch": patch,
        })
        assert response.status_code == 422
        assert patchSecret not in response.text
        assert "Invalid" in response.json()["error"]


def test_library_with_only_lock_can_initialize(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    (library / ".openlibr.lock").write_text("", encoding="utf-8")
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["library"]["exists"] is False
    assert payload["library"]["counts"] is None
    assert payload["library"]["git"] is False
    assert payload["writable"] is True
    assert payload["blockedReason"] is None

    response = client.post(
        "/api/admin/library/initialize", json={"revision": payload["revision"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "initialized"
    refreshed = _settings(client)
    assert refreshed["library"]["exists"] is True
    assert refreshed["library"]["counts"] == {"facts": 0, "derived": 0, "tags": 0}


def test_initialized_empty_library_reports_exists_and_corruption_null_counts(tmp_path):
    library = tmp_path / "library"
    writeLibrary(library, {name: "" for name in ("tag.jsonl", "fact.jsonl", "deriv.jsonl")})
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["library"]["exists"] is True
    assert payload["library"]["counts"] == {"facts": 0, "derived": 0, "tags": 0}
    assert payload["library"]["git"] is False
    assert payload["writable"] is True

    repeated = client.post(
        "/api/admin/library/initialize", json={"revision": payload["revision"]},
    )
    assert repeated.status_code == 409

    (library / "fact.jsonl").write_text("{broken JSONL", encoding="utf-8")
    corrupted = _settings(client)
    assert corrupted["library"]["exists"] is True
    assert corrupted["library"]["counts"] is None
    assert corrupted["writable"] is True
    assert corrupted["blockedReason"] is None


def test_fifo_config_is_rejected_without_blocking(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("FIFO creation is not available")
    import signal

    path = tmp_path / "config.json"
    os.mkfifo(path)

    def timeout(signum, frame):
        raise TimeoutError("FIFO configuration read blocked")

    previous = signal.signal(signal.SIGALRM, timeout)
    signal.setitimer(signal.ITIMER_REAL, 2.0)
    try:
        binding = loadConfig(path)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

    assert binding.config is None
    assert binding.error is not None
    assert "not a regular file" in binding.error


def test_invalid_origin_headers_return_403(tmp_path):
    client = TestClient(create_app(tmp_path / "config.json"))
    for origin in ("http://[::1", "http://testserver:not-a-port"):
        response = client.post(
            "/api/admin/config",
            json={"revision": None},
            headers={"Origin": origin},
        )
        assert response.status_code == 403
        assert response.json()["error"]
