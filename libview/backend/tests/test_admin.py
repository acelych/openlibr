from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from openlibr.agent import (
    AgentConfig, EnvironmentPolicy, EnvironmentUnavailable, ExecutionEnvironment,
    Harness, ModelConfig, PathConfig,
)
from openlibr.assembly.harness import HarnessProducts
from openlibr.config import Config
from openlibr.logging import RunLog

from libview.app import create_app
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
    return home


@pytest.fixture
def sandboxAvailable(tmp_path):
    """Model discovery opens the configured real sandbox, unlike static checks."""
    config = AgentConfig(PathConfig(tmp_path, tmp_path), exec=EnvironmentPolicy())
    try:
        ExecutionEnvironment(config)
    except EnvironmentUnavailable as error:
        pytest.skip(str(error))


@pytest.mark.parametrize("selector", ["bare", "home"])
def test_checks_probe_the_executable_from_the_configured_path(
    tmp_path, monkeypatch, selector,
):
    declared = Path.home() / "declared"
    ambient = tmp_path / "ambient"
    for directory, version in ((declared, "1.19.4"), (ambient, "0.0.0")):
        directory.mkdir()
        executable = directory / "probe-opencode"
        executable.write_text(f"#!/bin/sh\necho '{version}'\n", encoding="utf-8")
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(ambient) + os.pathsep + os.environ.get("PATH", ""))
    values = Config.defaults()
    values["harnesses"]["opencode"]["executable"] = (
        "probe-opencode" if selector == "bare" else "~/declared/probe-opencode"
    )
    values["environment"]["common"]["PATH"] = str(declared)
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode"]["status"] == "ready"
    assert "1.19.4" in checks["harness.opencode"]["detail"]


@pytest.fixture
def otherHarness(monkeypatch):
    class OtherHarness(Harness):
        """Other adapter"""

        name = "other"

        @classmethod
        def configSchema(cls):
            return ("endpoint",)

        @classmethod
        def validateConfig(cls, options) -> None:
            super().validateConfig(options)
            unknown = set(options) - {"endpoint"}
            if unknown:
                raise ValueError(f"Unknown other option: {sorted(unknown)[0]}")
            endpoint = options.get("endpoint")
            if not isinstance(endpoint, str) or not endpoint:
                raise ValueError("endpoint must be a nonempty string")

        def listModels(self):
            return []

        def _executeNative(self) -> None:
            return None

    monkeypatch.setitem(HarnessProducts._products, "other", OtherHarness)
    return OtherHarness


@pytest.fixture
def failingHarness(monkeypatch):
    class FailingHarness(Harness):
        """Failing adapter"""

        name = "broken"

        @classmethod
        def _configure(cls, rootBuilder, **assembly) -> None:
            raise RuntimeError("assembly exploded")

        def listModels(self):
            return []

        def _executeNative(self) -> None:
            return None

    monkeypatch.setitem(HarnessProducts._products, "broken", FailingHarness)
    return FailingHarness


@pytest.fixture
def brokenProtectionHarness(monkeypatch):
    class BrokenProtectionHarness(Harness):
        """Adapter with a broken protection contract"""

        name = "broken-protection"

        @classmethod
        def protectedPaths(cls, cfg, *, environment=None):
            raise RuntimeError("protection exploded")

        def listModels(self):
            return []

        def _executeNative(self) -> None:
            return None

    monkeypatch.setitem(
        HarnessProducts._products, "broken-protection",
        BrokenProtectionHarness,
    )
    return BrokenProtectionHarness


@pytest.fixture
def docVersionHarness(monkeypatch):
    class DocVersionHarness(Harness):
        """Doc version 9.9.9 adapter"""

        name = "doc-version"

        def listModels(self):
            return []

        def _executeNative(self) -> None:
            return None

    monkeypatch.setitem(
        HarnessProducts._products, "doc-version", DocVersionHarness,
    )
    return DocVersionHarness


def _writeValues(path: Path, values: dict) -> Config:
    config = Config(path, values)
    config.save()
    return config


def _settings(client: TestClient) -> dict:
    response = client.get("/api/admin/settings")
    assert response.status_code == 200, response.text
    return response.json()


def _revision(client: TestClient) -> str:
    revision = _settings(client)["revision"]
    assert isinstance(revision, str) and revision
    return revision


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
    assert payload["library"]["counts"] is None
    assert payload["library"]["git"] is False
    assert payload["library"]["checkpointPresent"] is False
    assert payload["values"]["defaultHarness"] == "opencode"
    assert payload["values"]["environment"]["opencode"]["OPENCODE_DISABLE_PROJECT_CONFIG"] is None
    assert "environment.opencode.OPENCODE_DISABLE_PROJECT_CONFIG" in payload["redactedFields"]
    assert payload["harnesses"] == [
        {
            "name": "native",
            "description": (
                "Non-streaming chat completions with the explicitly allowed tools."
            ),
        },
        {
            "name": "opencode",
            "description": (
                "OpenCode 1.19.4 CLI with native configuration and session state."
            ),
        },
    ]
    assert not path.exists()
    assert not path.parent.exists()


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


def test_invalid_config_is_reported_without_overwriting(tmp_path):
    path = tmp_path / "invalid" / "config.json"
    path.parent.mkdir()
    path.write_text('{"secret": "S3CR3T-IN-FILE"', encoding="utf-8")
    client = TestClient(create_app(path))
    settings = client.get("/api/admin/settings")
    assert settings.status_code == 422
    assert "S3CR3T-IN-FILE" not in settings.text
    checks = client.get("/api/admin/checks")
    assert checks.status_code == 422
    created = client.post("/api/admin/config", json={"revision": None})
    assert created.status_code == 409
    assert path.read_text(encoding="utf-8") == '{"secret": "S3CR3T-IN-FILE"'


def test_settings_put_merges_fields_and_rejects_stale_or_redacted_values(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    secrets = config.toDict()
    secrets["environment"]["common"]["SECRET_TOKEN"] = "S3CR3T-UNIQUE-VALUE"
    _writeValues(config.configFile, secrets)
    client = TestClient(create_app(config.configFile))
    before = _settings(client)
    assert "S3CR3T-UNIQUE-VALUE" not in json.dumps(before)
    assert "environment.common.SECRET_TOKEN" in before["redactedFields"]

    response = client.put("/api/admin/settings", json={
        "revision": before["revision"],
        "patch": {"logging": {"level": "DEBUG"}},
    })
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["values"]["logging"]["level"] == "DEBUG"
    assert updated["revision"] != before["revision"]
    assert updated["values"]["environment"]["common"]["SECRET_TOKEN"] is None
    saved = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert saved["environment"]["common"]["SECRET_TOKEN"] == "S3CR3T-UNIQUE-VALUE"
    assert saved["logging"]["level"] == "DEBUG"

    stale = client.put("/api/admin/settings", json={
        "revision": before["revision"],
        "patch": {"logging": {"level": "ERROR"}},
    })
    assert stale.status_code == 409

    placeholder = client.put("/api/admin/settings", json={
        "revision": updated["revision"],
        "patch": {"environment": {"common": {"SECRET_TOKEN": "***"}}},
    })
    assert placeholder.status_code == 400

    unknownPath = client.put("/api/admin/settings", json={
        "revision": updated["revision"],
        "patch": {"paths": {"workDirectory": str(tmp_path / "work")}},
    })
    assert unknownPath.status_code == 400
    assert "S3CR3T-UNIQUE-VALUE" not in placeholder.text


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


def test_library_path_change_rejects_unsafe_boundaries(tmp_path):
    library = tmp_path / "library"
    writeLibrary(library, {})
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    for target in (str(config.configFile), str(logs)):
        response = client.put("/api/admin/settings", json={
            "revision": revision,
            "patch": {"paths": {"library": target}},
        })
        assert response.status_code == 400
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    symlink = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"paths": {"library": str(link)}},
    })
    assert symlink.status_code == 400


def test_checks_are_static_and_separate_version_from_model_request(tmp_path):
    config = writeConfig(tmp_path, tmp_path / "library")
    client = TestClient(create_app(config.configFile))
    payload = client.get("/api/admin/checks").json()
    checks = {item["name"]: item for item in payload["checks"]}
    assert checks["python"]["status"] == "ready"
    assert checks["git"]["status"] in {"ready", "missing", "unavailable"}
    harness = checks["harness.opencode"]
    if harness["status"] == "ready":
        assert "no model request" in harness["detail"]
    assert checks["sandbox.model"]["status"] == "unsupported"
    assert checks["path.library"]["status"] == "ready"
    assert all(item["status"] in {"ready", "missing", "unsupported", "unavailable"} for item in payload["checks"])


def test_models_uses_harness_discovery_without_filtering_malformed_output(
    tmp_path, sandboxAvailable,
):
    library = tmp_path / "library"
    script = tmp_path / "fake-opencode"
    script.write_text(
        "#!/bin/sh\n"
        "echo 'openai/gpt-5.4'\n"
        "echo 'cannbot/GLM-5.3'\n"
        "echo 'SECRET-STDERR' >&2\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    values = Config.defaults()
    values["paths"]["library"] = str(library)
    values["harnesses"]["opencode"]["executable"] = str(script)
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    response = client.get("/api/admin/models", params={"harness": "opencode"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is True
    assert payload["models"] == ["openai/gpt-5.4", "cannbot/GLM-5.3"]
    assert payload["reason"] is None
    assert "SECRET-STDERR" not in response.text

    script.write_text(
        "#!/bin/sh\necho 'openai/gpt-5.4'\necho 'not-a-model'\n",
        encoding="utf-8",
    )
    malformed = client.get("/api/admin/models", params={"harness": "opencode"})
    assert malformed.status_code == 200
    assert malformed.json()["available"] is False
    assert malformed.json()["models"] == []
    assert "RuntimeError" in malformed.json()["reason"]

    script.write_text("#!/bin/sh\necho 'SECRET-STDERR' >&2\nexit 3\n", encoding="utf-8")
    failed = client.get("/api/admin/models", params={"harness": "opencode"})
    assert failed.status_code == 200
    assert failed.json()["available"] is False
    assert failed.json()["models"] == []
    assert "SECRET-STDERR" not in failed.text
    assert "RuntimeError" in failed.json()["reason"]

    unknown = client.get("/api/admin/models", params={"harness": "missing"})
    assert unknown.status_code == 404


def test_other_registered_harness_accepts_only_its_own_transport_options(
    tmp_path, monkeypatch, otherHarness, sandboxAvailable,
):
    OtherHarness = otherHarness
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["harnesses"]["other"] = {"endpoint": "https://example.test"}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert {item["name"] for item in payload["harnesses"]} == {
        "native", "opencode", "other",
    }

    for field, value in (
        ("agent", "openlibr"),
        ("promptMode", "append"),
        ("permissions", "allow"),
    ):
        response = client.put("/api/admin/settings", json={
            "revision": payload["revision"],
            "patch": {"harnesses": {"other": {field: value}}},
        })
        assert response.status_code == 400, (field, response.text)
        assert "unsupported" in response.text

    accepted = client.put("/api/admin/settings", json={
        "revision": payload["revision"],
        "patch": {"harnesses": {"other": {"endpoint": "https://changed.test"}}},
    })
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["values"]["harnesses"]["other"]["endpoint"] == "https://changed.test"

    switched = client.put("/api/admin/settings", json={
        "revision": accepted.json()["revision"],
        "patch": {"defaultHarness": "other"},
    })
    assert switched.status_code == 200, switched.text
    assert switched.json()["values"]["defaultHarness"] == "other"

    monkeypatch.setattr(OtherHarness, "listModels", lambda self: [
        ModelConfig("other", "model-a"),
        ModelConfig("other", "model-b"),
    ])
    models = client.get("/api/admin/models", params={"harness": "other"})
    assert models.status_code == 200
    assert models.json()["available"] is True
    assert models.json()["models"] == ["other/model-a", "other/model-b"]
    assert models.json()["reason"] is None

    monkeypatch.setattr(OtherHarness, "listModels", lambda self: [])
    empty = client.get("/api/admin/models", params={"harness": "other"})
    assert empty.status_code == 200
    assert empty.json()["available"] is False
    assert empty.json()["models"] == []
    assert empty.json()["reason"] is None


def test_native_models_render_the_configured_model_id(
    tmp_path, monkeypatch, sandboxAvailable,
):
    from openlibr.agent.harness.native import NativeHarness

    monkeypatch.setattr(NativeHarness, "listModels", lambda self: [
        ModelConfig("native", "local/model"),
    ])
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    response = client.get("/api/admin/models", params={"harness": "native"})
    assert response.status_code == 200, response.text
    assert response.json() == {
        "harness": "native",
        "available": True,
        "models": ["local/model"],
        "reason": None,
    }


def test_null_library_keeps_runtime_writes_available_and_creates_no_library(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = None
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    payload = _settings(client)
    assert payload["writable"] is True
    assert payload["blockedReason"] is None
    assert payload["library"]["writable"] is False
    assert "library" in payload["library"]["blockedReason"].lower()

    native = tmp_path / "native.json"
    native.write_text("{}", encoding="utf-8")
    for patch in (
        {"harnesses": {"opencode": {"model": "openai/gpt-5.4"}}},
        {"logging": {"level": "DEBUG"}},
        {"environment": {"common": {"PLAIN": "value"}}},
        {"paths": {"opencodeConfig": str(native)}},
    ):
        revision = _revision(client)
        response = client.put("/api/admin/settings", json={"revision": revision, "patch": patch})
        assert response.status_code == 200, (patch, response.text)
        assert response.json()["library"]["writable"] is False
    assert _settings(client)["values"]["paths"]["library"] is None
    assert not (tmp_path / "library").exists()
    assert native.read_text(encoding="utf-8") == "{}"

    revision = _revision(client)
    cleared = client.put("/api/admin/settings", json={
        "revision": revision, "patch": {"paths": {"library": None}},
    })
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["values"]["paths"]["library"] is None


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
    config = _writeValues(tmp_path / "config.json", values)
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
    config = _writeValues(tmp_path / "config.json", values)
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


def test_harness_version_requires_the_supported_release(tmp_path):
    script = tmp_path / "fake-opencode"
    script.write_text("#!/bin/sh\necho '1.20.0'\n", encoding="utf-8")
    script.chmod(0o755)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["harnesses"]["opencode"]["executable"] = str(script)
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode"]["status"] == "unsupported"
    assert "1.19.4" in checks["harness.opencode"]["detail"]

    script.write_text("#!/bin/sh\necho '1.19.4'\n", encoding="utf-8")
    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode"]["status"] == "ready"


def test_supported_version_comes_from_the_harness_not_the_docstring(
    tmp_path, docVersionHarness, monkeypatch,
):
    script = tmp_path / "fake-version"
    script.write_text("#!/bin/sh\necho '1.0.0'\n", encoding="utf-8")
    script.chmod(0o755)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "doc-version"
    values["harnesses"]["doc-version"] = {"executable": str(script)}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.doc-version"]["status"] == "ready"

    monkeypatch.setattr(docVersionHarness, "supportedVersion", "2.0.0")
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.doc-version"]["status"] == "unsupported"
    assert "2.0.0" in checks["harness.doc-version"]["detail"]


def test_adapter_assembly_failure_is_a_first_class_check_and_save_error(
    tmp_path, failingHarness,
):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "broken"
    values["harnesses"]["broken"] = {}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    response = client.get("/api/admin/checks")
    assert response.status_code == 200, response.text
    checks = {item["name"]: item for item in response.json()["checks"]}
    assert checks["harness.broken"]["status"] == "unavailable"
    assert "assembly failed" in checks["harness.broken"]["detail"]
    assert checks["harness.broken.configFile"]["status"] == "unavailable"

    newLibrary = tmp_path / "new-library"
    saved = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"paths": {"library": str(newLibrary)}},
    })
    assert saved.status_code == 422, saved.text
    assert "assembly failed" in saved.json()["error"]
    assert not newLibrary.exists()
    assert _settings(client)["values"]["paths"]["library"] == str(
        tmp_path / "library",
    )


def test_adapter_protected_paths_failure_is_a_first_class_check_error(
    tmp_path, brokenProtectionHarness,
):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "broken-protection"
    values["harnesses"]["broken-protection"] = {}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    response = client.get("/api/admin/checks")
    assert response.status_code == 200, response.text
    checks = {item["name"]: item for item in response.json()["checks"]}
    assert checks["harness.broken-protection"]["status"] == "unavailable"
    assert "protected paths failed" in checks["harness.broken-protection"]["detail"]


def test_native_host_policy_without_network_is_rejected_on_save(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
    }
    config = _writeValues(tmp_path / "config.json", values)
    original = config.configFile.read_bytes()
    client = TestClient(create_app(config.configFile))

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"executionEnvironment": {"mode": "host", "network": False}},
    })
    assert response.status_code == 422, response.text
    assert "network=False" in response.json()["error"]
    assert config.configFile.read_bytes() == original


def test_library_cannot_overlap_common_environment_adapter_roots(tmp_path):
    configHome = tmp_path / "xdg-config"
    dataHome = tmp_path / "xdg-data"
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["environment"]["common"]["XDG_CONFIG_HOME"] = str(configHome)
    values["environment"]["common"]["XDG_DATA_HOME"] = str(dataHome)
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)

    for target in (
        configHome / "opencode" / "auth.json",
        dataHome / "opencode" / "auth.json",
    ):
        response = client.put("/api/admin/settings", json={
            "revision": revision,
            "patch": {"paths": {"library": str(target)}},
        })
        assert response.status_code == 400, response.text
        assert "authentication" in response.json()["error"]
    assert _settings(client)["values"]["paths"]["library"] == str(
        tmp_path / "library",
    )


def test_native_config_resource_and_model_environment(tmp_path, sandboxAvailable):
    native = tmp_path / "native.json"
    script = tmp_path / "fake-opencode"
    script.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"--version\" ]; then echo '1.19.4'; exit 0; fi\n"
        "if [ -n \"$OPENCODE_CONFIG\" ] && [ -f \"$OPENCODE_CONFIG\" ]; then\n"
        "  echo 'openai/gpt-5.4'\n"
        "  exit 0\n"
        "fi\n"
        "exit 4\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["paths"]["opencodeConfig"] = str(native)
    values["harnesses"]["opencode"]["executable"] = str(script)
    values["environment"]["opencode"]["OPENCODE_CONFIG"] = "native.json"
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode.configFile"]["status"] == "missing"
    assert checks["sandbox.model"]["status"] == "unavailable"

    native.write_text("{}", encoding="utf-8")
    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode.configFile"]["status"] == "ready"
    assert checks["sandbox.model"]["status"] == "ready"

    models = client.get("/api/admin/models", params={"harness": "opencode"}).json()
    assert models["available"] is True
    assert models["models"] == ["openai/gpt-5.4"]

    native.unlink()
    native.symlink_to(tmp_path / "elsewhere.json")
    checks = {item["name"]: item for item in client.get("/api/admin/checks").json()["checks"]}
    assert checks["harness.opencode.configFile"]["status"] == "unavailable"


def test_native_environment_is_not_a_harness_setting(tmp_path):
    secret = "SYNTHETIC-NATIVE-SECRET"
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key_env": "CUSTOM_BEARER",
        },
        "workDirectory": None,
        "environment": {"CUSTOM_BEARER": secret},
    }
    values["environment"]["native"] = {"CUSTOM_BEARER": secret}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    payload = _settings(client)
    assert secret not in json.dumps(payload)
    response = client.put("/api/admin/settings", json={
        "revision": payload["revision"],
        "patch": {"harnesses": {"native": {"model": "local/model-2"}}},
    })
    assert response.status_code == 400
    assert "unsupported fields" in response.text


def test_invalid_native_config_save_is_refused_without_overwrite(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    original = config.configFile.read_bytes()
    revision = _revision(client)

    for patch in (
        {"harnesses": {"native": {"gateway": "ftp://example.test/v1"}}},
        {"harnesses": {
            "native": {"gateway": {
                "base_url": "http://127.0.0.1:8080/v1",
                "unknown": True,
            }},
        }},
        {"harnesses": {"native": {"gateway": {"unknown": True}}}},
        {"harnesses": {"native": {"gateway": 123}}},
        {"harnesses": {"native": {"model": ""}}},
        {"harnesses": {"native": {"requestTimeout": 0}}},
        {"harnesses": {"native": {"allowedTools": ["not-a-native-tool"]}}},
    ):
        response = client.put("/api/admin/settings", json={
            "revision": revision, "patch": patch,
        })
        assert response.status_code == 422, (patch, response.text)
        assert config.configFile.read_bytes() == original

    missing = Config.defaults()
    missing["paths"]["library"] = str(tmp_path / "missing-library")
    missingConfig = _writeValues(tmp_path / "missing" / "config.json", missing)
    missingClient = TestClient(create_app(missingConfig.configFile))
    missingRevision = _revision(missingClient)
    rejected = missingClient.put("/api/admin/settings", json={
        "revision": missingRevision,
        "patch": {"harnesses": {"native": {"model": "local/model"}}},
    })
    assert rejected.status_code == 422
    assert "gateway" in rejected.json()["error"]
    assert json.loads(
        missingConfig.configFile.read_text(encoding="utf-8"),
    )["harnesses"].get("native") is None


@pytest.mark.parametrize("workDirectory", [123, ""])
def test_invalid_native_work_directory_is_refused(tmp_path, workDirectory):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "workDirectory": workDirectory,
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    original = config.configFile.read_bytes()
    revision = _revision(client)

    response = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"harnesses": {"native": {"model": "local/model-2"}}},
    })

    assert response.status_code == 400, response.text
    assert "unsupported fields" in response.text
    assert config.configFile.read_bytes() == original


def test_native_gateway_patch_saves_and_checks_api_key(tmp_path, monkeypatch):
    variable = "LIBVIEW_NATIVE_GATEWAY_KEY"
    secret = "SYNTHETIC-GATEWAY-SECRET"
    monkeypatch.delenv(variable, raising=False)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {"model": "local/model"}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    gateway = {
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key_env": variable,
    }

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"harnesses": {"native": {"gateway": gateway}}},
    })
    assert response.status_code == 200, response.text
    projected = response.json()
    assert projected["values"]["harnesses"]["native"]["gateway"] == {
        "base_url": "http://127.0.0.1:8080/v1",
        "api_key_env": None,
    }
    assert "harnesses.native.gateway.api_key_env" in projected["redactedFields"]
    saved = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert saved["harnesses"]["native"]["gateway"] == gateway

    missing = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert missing["harness.native"]["status"] == "missing"
    assert variable in missing["harness.native"]["detail"]

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"environment": {"native": {variable: secret}}},
    })
    assert response.status_code == 200, response.text
    assert secret not in response.text
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "ready"
    assert "no model request" in checks["harness.native"]["detail"]
    assert secret not in json.dumps(checks)


def test_native_gateway_string_patch_saves(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {"model": "local/model"}
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"harnesses": {"native": {
            "gateway": "http://127.0.0.1:8080/v1",
        }}},
    })
    assert response.status_code == 200, response.text
    saved = json.loads(config.configFile.read_text(encoding="utf-8"))
    assert saved["harnesses"]["native"]["gateway"] == (
        "http://127.0.0.1:8080/v1"
    )

    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "ready"


def test_native_legacy_gateway_fields_are_rejected(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": "http://127.0.0.1:8080/v1",
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    original = config.configFile.read_bytes()

    for patch in (
        {"harnesses": {"native": {
            "baseUrl": "http://127.0.0.1:8080/v1",
        }}},
        {"harnesses": {"native": {"apiKeyEnv": "CUSTOM_BEARER"}}},
        {"harnesses": {"native": {"gateway": {
            "base_url": "http://127.0.0.1:8080/v1",
            "baseUrl": "http://127.0.0.1:9090/v1",
        }}}},
    ):
        response = client.put("/api/admin/settings", json={
            "revision": _revision(client), "patch": patch,
        })
        assert response.status_code in {400, 422}, (patch, response.text)
        assert config.configFile.read_bytes() == original


def test_native_checks_use_native_prerequisites_without_native_binary(tmp_path, monkeypatch):
    import libview.admin.version as admin_version

    secret = "SYNTHETIC-NATIVE-SECRET"
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key_env": "CUSTOM_BEARER",
        },
    }
    values["environment"]["native"] = {"CUSTOM_BEARER": secret}
    config = _writeValues(tmp_path / "config.json", values)

    probed: list[str] = []
    realWhich = admin_version.shutil.which

    def fakeWhich(executable, *args, **kwargs):
        probed.append(executable)
        if executable == "opencode":
            return None
        return realWhich(executable, *args, **kwargs)

    monkeypatch.setattr(admin_version.shutil, "which", fakeWhich)
    client = TestClient(create_app(config.configFile))
    response = client.get("/api/admin/checks")
    assert response.status_code == 200, response.text
    checks = {item["name"]: item for item in response.json()["checks"]}
    assert checks["harness.native"]["status"] == "ready"
    assert "no model request" in checks["harness.native"]["detail"]
    assert "harness.opencode" not in checks
    assert checks["harness.native.configFile"]["status"] == "unsupported"
    assert checks["sandbox.model"]["status"] == "ready"
    assert checks["python"]["status"] == "ready"
    assert "git" in checks
    assert "native" not in probed
    assert "opencode" not in probed
    assert secret not in response.text


def test_native_checks_distinguish_missing_and_invalid_settings(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "missing" / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {"model": "local/model"}
    missingConfig = _writeValues(tmp_path / "missing" / "config.json", values)
    missingClient = TestClient(create_app(missingConfig.configFile))
    missing = {
        item["name"]: item
        for item in missingClient.get("/api/admin/checks").json()["checks"]
    }
    assert missing["harness.native"]["status"] == "missing"
    assert "gateway" in missing["harness.native"]["detail"]

    invalidValues = Config.defaults()
    invalidValues["paths"]["library"] = str(tmp_path / "invalid" / "library")
    invalidValues["defaultHarness"] = "native"
    invalidValues["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "ftp://example.test/v1"},
    }
    invalidConfig = _writeValues(tmp_path / "invalid" / "config.json", invalidValues)
    invalidClient = TestClient(create_app(invalidConfig.configFile))
    invalid = {
        item["name"]: item
        for item in invalidClient.get("/api/admin/checks").json()["checks"]
    }
    assert invalid["harness.native"]["status"] == "unavailable"
    assert "base_url" in invalid["harness.native"]["detail"]


def test_native_loaded_legacy_fields_are_unsupported(tmp_path):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "baseUrl": "http://127.0.0.1:8080/v1",
        "apiKeyEnv": "CUSTOM_BEARER",
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "unavailable"
    assert "unsupported" in checks["harness.native"]["detail"]
    assert "baseUrl" in checks["harness.native"]["detail"]


@pytest.mark.parametrize(
    "harnessEnvironment, environmentScopes",
    [
        ({}, {}),
        ({"LIBVIEW_NATIVE_TEST_KEY": ""}, {}),
        (
            {"LIBVIEW_NATIVE_TEST_KEY": "nested-nonempty"},
            {"native": {"LIBVIEW_NATIVE_TEST_KEY": ""}},
        ),
        (
            {"LIBVIEW_NATIVE_TEST_KEY": "nested-nonempty"},
            {"common": {"LIBVIEW_NATIVE_TEST_KEY": ""}},
        ),
    ],
)
def test_native_checks_require_nonempty_effective_api_key_environment(
    tmp_path, monkeypatch, harnessEnvironment, environmentScopes,
):
    variable = "LIBVIEW_NATIVE_TEST_KEY"
    monkeypatch.delenv(variable, raising=False)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key_env": variable,
        },
    }
    if harnessEnvironment:
        values["environment"]["native"] = harnessEnvironment
    for scope, environment in environmentScopes.items():
        values["environment"][scope] = environment
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    response = client.get("/api/admin/checks")
    assert response.status_code == 200, response.text
    checks = {item["name"]: item for item in response.json()["checks"]}
    expected = (
        "ready"
        if harnessEnvironment.get(variable)
        and not environmentScopes.get("native", {}).get(variable) == ""
        else "missing"
    )
    assert checks["harness.native"]["status"] == expected
    if expected == "missing":
        assert variable in checks["harness.native"]["detail"]
    assert "nested-nonempty" not in response.text


def test_native_checks_use_only_whitelisted_inherited_api_key_environment(
    tmp_path, monkeypatch,
):
    variable = "LIBVIEW_INHERITED_NATIVE_KEY"
    secret = "SYNTHETIC-INHERITED-NATIVE-SECRET"
    monkeypatch.setenv(variable, secret)

    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "unlisted" / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {
            "base_url": "http://127.0.0.1:8080/v1",
            "api_key_env": variable,
        },
    }
    unlisted = _writeValues(tmp_path / "unlisted" / "config.json", values)
    unlistedClient = TestClient(create_app(unlisted.configFile))
    unlistedResponse = unlistedClient.get("/api/admin/checks")
    unlistedChecks = {
        item["name"]: item for item in unlistedResponse.json()["checks"]
    }
    assert unlistedChecks["harness.native"]["status"] == "missing"
    assert secret not in unlistedResponse.text

    values["paths"]["library"] = str(tmp_path / "listed" / "library")
    values["executionEnvironment"]["inheritEnvironment"] = [
        *values["executionEnvironment"]["inheritEnvironment"],
        variable,
    ]
    listed = _writeValues(tmp_path / "listed" / "config.json", values)
    listedClient = TestClient(create_app(listed.configFile))
    listedResponse = listedClient.get("/api/admin/checks")
    listedChecks = {
        item["name"]: item for item in listedResponse.json()["checks"]
    }
    assert listedChecks["harness.native"]["status"] == "ready"
    assert secret not in listedResponse.text


def test_native_checks_report_missing_worker_resource(tmp_path, monkeypatch):
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
    }
    config = _writeValues(tmp_path / "config.json", values)
    from openlibr.agent.harness.native import NativeHarness
    monkeypatch.setattr(
        NativeHarness, "transportPath",
        classmethod(lambda cls: tmp_path / "missing-worker.py"),
    )
    client = TestClient(create_app(config.configFile))
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "unavailable"
    assert "worker" in checks["harness.native"]["detail"]


def test_native_config_file_contents_are_validated_on_save_and_checks(tmp_path):
    native = tmp_path / "native.json"
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "config_file": "native.json",
    }
    config = _writeValues(tmp_path / "config.json", values)
    original = config.configFile.read_bytes()
    client = TestClient(create_app(config.configFile))

    for contents in (
        {"requestTimeout": -1},
        {"allowedTools": ["unknown"]},
        {"baseUrl": "http://example.test/v1"},
    ):
        native.write_text(json.dumps(contents), encoding="utf-8")
        response = client.put("/api/admin/settings", json={
            "revision": _revision(client),
            "patch": {"harnesses": {"native": {"model": "local/model-2"}}},
        })
        assert response.status_code == 422, (contents, response.text)
        assert config.configFile.read_bytes() == original
        checks = {
            item["name"]: item
            for item in client.get("/api/admin/checks").json()["checks"]
        }
        assert checks["harness.native"]["status"] == "unavailable", contents


def test_native_config_file_must_be_a_readable_json_object(tmp_path):
    native = tmp_path / "native.json"
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "config_file": "native.json",
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))

    def assertRejected() -> None:
        response = client.put("/api/admin/settings", json={
            "revision": _revision(client),
            "patch": {"harnesses": {"native": {"model": "local/model-2"}}},
        })
        assert response.status_code == 422, response.text
        checks = {
            item["name"]: item
            for item in client.get("/api/admin/checks").json()["checks"]
        }
        assert checks["harness.native"]["status"] == "unavailable"

    native.write_bytes(b"\xff\xfe")
    assertRejected()
    native.write_text("{", encoding="utf-8")
    assertRejected()
    native.write_text("[]", encoding="utf-8")
    assertRejected()
    native.unlink()
    assertRejected()
    native.mkdir()
    assertRejected()


def test_native_relative_config_file_is_anchored_at_config_directory(tmp_path):
    directory = tmp_path / "nested"
    directory.mkdir()
    native = directory / "native.json"
    native.write_text(
        json.dumps({"requestTimeout": 9, "allowedTools": ["run_command"]}),
        encoding="utf-8",
    )
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "config_file": "native.json",
    }
    config = _writeValues(directory / "config.json", values)
    client = TestClient(create_app(config.configFile))

    response = client.put("/api/admin/settings", json={
        "revision": _revision(client),
        "patch": {"harnesses": {"native": {"model": "local/model-2"}}},
    })
    assert response.status_code == 200, response.text
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "ready"


@pytest.mark.parametrize("kind", ["missing", "non-executable", "failing-probe"])
def test_native_check_rejects_unusable_executable(tmp_path, kind):
    executable = tmp_path / "native-python"
    if kind == "non-executable":
        executable.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        executable.chmod(0o644)
    elif kind == "failing-probe":
        executable.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        executable.chmod(0o755)
    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "native"
    values["harnesses"]["native"] = {
        "model": "local/model",
        "gateway": {"base_url": "http://127.0.0.1:8080/v1"},
        "executable": str(executable),
    }
    config = _writeValues(tmp_path / "config.json", values)
    client = TestClient(create_app(config.configFile))
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.native"]["status"] == "unavailable"


def test_native_checks_report_unregistered_selected_harness_without_opencode_probe(
    tmp_path, monkeypatch,
):
    import libview.admin.version as admin_version

    values = Config.defaults()
    values["paths"]["library"] = str(tmp_path / "library")
    values["defaultHarness"] = "ghost"
    values["harnesses"]["ghost"] = {"model": "ghost/model"}
    config = _writeValues(tmp_path / "config.json", values)

    probed: list[str] = []
    realWhich = admin_version.shutil.which

    def fakeWhich(executable, *args, **kwargs):
        probed.append(executable)
        return realWhich(executable, *args, **kwargs)

    monkeypatch.setattr(admin_version.shutil, "which", fakeWhich)
    client = TestClient(create_app(config.configFile))
    checks = {
        item["name"]: item
        for item in client.get("/api/admin/checks").json()["checks"]
    }
    assert checks["harness.ghost"]["status"] == "unavailable"
    assert "not registered" in checks["harness.ghost"]["detail"]
    assert "harness.opencode" not in checks
    assert "harness.ghost.configFile" not in checks
    assert "sandbox.model" not in checks
    assert "opencode" not in probed


def test_invalid_config_and_patch_errors_do_not_reflect_values(tmp_path):
    secret = "S3CR3T-VALID-JSON-VALUE"
    values = Config.defaults()
    values["logging"]["level"] = secret
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    client = TestClient(create_app(path))
    for response in (
        client.get("/api/admin/settings"),
        client.get("/api/admin/checks"),
        client.get("/api/admin/models", params={"harness": "opencode"}),
    ):
        assert response.status_code == 422
        assert secret not in response.text
    assert path.read_text(encoding="utf-8") == json.dumps(values)

    config = writeConfig(tmp_path / "valid", tmp_path / "valid" / "library")
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)
    patchSecret = "S3CR3T-PATCH-VALUE"
    for patch in (
        {"logging": {"level": patchSecret}},
        {"defaultHarness": patchSecret},
        {"environment": {"common": {"BAD=NAME": patchSecret}}},
    ):
        response = client.put("/api/admin/settings", json={
            "revision": revision, "patch": patch,
        })
        assert response.status_code == 422
        assert patchSecret not in response.text
        assert "Invalid" in response.json()["error"]


def test_native_config_must_not_overlap_the_library(tmp_path):
    library = tmp_path / "library"
    before, _after, _tagId, _expIds = buildContents()
    writeLibrary(library, before)
    config = writeConfig(tmp_path, library)
    client = TestClient(create_app(config.configFile))
    revision = _revision(client)

    inside = library / "native.json"
    response = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"paths": {"opencodeConfig": str(inside)}},
    })
    assert response.status_code == 400

    native = tmp_path / "native.json"
    native.write_text("{}", encoding="utf-8")
    response = client.put("/api/admin/settings", json={
        "revision": revision,
        "patch": {"paths": {"library": str(native)}},
    })
    assert response.status_code == 400
    assert _settings(client)["library"]["path"] == str(library.resolve())
    assert _settings(client)["values"]["paths"]["opencodeConfig"] is None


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
