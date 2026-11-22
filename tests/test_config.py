"""Config initialization and resource semantics, using isolated user directories."""

import hashlib
import json
import os
from pathlib import Path
import stat

import pytest

from openlibr import Config
from openlibr.agent import AgentConfig


pytestmark = pytest.mark.unit


def test_first_run_creates_complete_json_only(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    config = Config.load()
    expected = tmp_path / ".config" / "openlibr" / "config.json"
    assert config.configFile == expected
    assert config.configDirectory == expected.parent
    assert json.loads(expected.read_text()) == Config.defaults()
    assert list(expected.parent.iterdir()) == [expected]
    assert not config.getPath("library").exists()
    # The file can hold credentials in environment overrides.
    assert stat.S_IMODE(expected.stat().st_mode) == 0o600


def test_existing_json_is_not_overwritten_or_automatically_rewritten(tmp_path):
    path = tmp_path / "config.json"
    original = '{"paths": {"library": "my-library"}}\n'
    path.write_text(original)
    config = Config.load(path)
    assert config.getPath("library") == Path("my-library")
    assert config.model is None
    assert path.read_text() == original


@pytest.mark.parametrize("section", [
    {"harnesses": {"opencode": {"model": "vendor/model"}}},
    {"defaultHarness": "opencode"},
    {"environment": {"common": {}}},
    {"executionEnvironment": {"mode": "host"}},
])
def test_agent_owned_sections_are_rejected_with_a_migration_pointer(tmp_path, section):
    path = tmp_path / "config.json"
    original = json.dumps({"paths": {"library": "library"}, **section})
    path.write_text(original)
    with pytest.raises(ValueError, match=r"Agent-owned configuration sections"):
        Config.load(path)
    assert path.read_text() == original
    config = Config.load(tmp_path / "fresh.json")
    before = config.toDict()
    with pytest.raises(ValueError, match=r"Agent-owned configuration sections"):
        config.update(section)
    assert config.toDict() == before


def test_agent_migration_hint_uses_the_agent_directory(
    monkeypatch, tmp_path,
):
    agentRoot = tmp_path / "custom-agent"
    monkeypatch.setenv(AgentConfig.ENVIRONMENT, str(agentRoot))
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "paths": {"library": "library"},
        "defaultHarness": "opencode",
    }))
    with pytest.raises(ValueError) as error:
        Config.load(path)
    assert str(agentRoot / "config.json") in str(error.value)


@pytest.mark.parametrize("pathName", [
    "opencodeConfig", "opencodeDatabase", "opencodeAlwaysOn",
])
def test_agent_owned_resource_paths_are_rejected_with_a_migration_pointer(
    tmp_path, pathName,
):
    path = tmp_path / "config.json"
    original = json.dumps({
        "paths": {"library": "library", pathName: "agent-owned"},
    })
    path.write_text(original)
    with pytest.raises(ValueError, match=r"Agent-owned resource paths"):
        Config.load(path)
    assert path.read_text() == original

    config = Config.load(tmp_path / "fresh.json")
    before = config.toDict()
    with pytest.raises(ValueError, match=r"Agent-owned resource paths"):
        config.update({"paths": {pathName: "agent-owned"}})
    assert config.toDict() == before


def test_legacy_work_directory_is_rejected_with_a_migration_pointer(tmp_path):
    path = tmp_path / "config.json"
    original = json.dumps({"paths": {"library": "library", "workDirectory": "work"}})
    path.write_text(original)
    with pytest.raises(ValueError, match="Agent-owned resource paths"):
        Config.load(path)
    assert path.read_text() == original


@pytest.mark.parametrize("content", ["not JSON", "[]", '{"environment": []}', '{"unknown": 1}', '{"number": NaN}'])
def test_invalid_existing_config_is_reported_without_replacement(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(content)
    with pytest.raises(ValueError, match="Invalid OpenLibr configuration"):
        Config.load(path)
    assert path.read_text() == content


def test_paths_keep_their_configured_form_without_expansion(monkeypatch, tmp_path):
    config = Config.load(tmp_path / "settings" / "config.json")
    monkeypatch.chdir(tmp_path)
    config.update({"paths": {"custom": "resources", "home": "~/resource", "unused": None}})
    assert config.getPath("custom") == Path("resources")
    assert config.getPath("home") == Path("~/resource")
    assert config.getPath("unused") is None
    assert config.ensureDirectory("custom").is_dir()
    assert config.ensureDirectory("custom") == Path("resources")
    with pytest.raises(KeyError):
        config.getPath("typo")
    with pytest.raises(ValueError, match="not configured"):
        config.ensureDirectory("unused")


def test_config_location_cannot_redirect_itself(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(ValueError, match="configuration location"):
        config.update({"paths": {"configDirectory": "somewhere-else"}})
    assert config.configDirectory == tmp_path


def test_model_selection_is_validated_and_owned_by_openlibr(tmp_path):
    config = Config.load(tmp_path / "config.json")
    before = config.toDict()
    with pytest.raises(ValueError, match="model"):
        config.update({"model": ""})
    assert config.toDict() == before
    config.update({"model": "vendor/model"})
    assert config.model == "vendor/model"
    exported = config.toDict()
    exported["model"] = "changed/model"
    assert config.model == "vendor/model"
    config.save()
    assert stat.S_IMODE(config.configFile.stat().st_mode) == 0o600
    assert Config.load(config.configFile).model == "vendor/model"


def test_save_failure_keeps_original_file_and_removes_temporary_file(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    original = config.configFile.read_text()
    config.update({"paths": {"library": "new"}})

    def fail(*args):
        raise OSError("simulated storage failure")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="storage failure"):
        config.save()
    assert config.configFile.read_text() == original
    assert {path.name for path in tmp_path.iterdir()} == {
        config.configFile.name, f".{config.configFile.name}.lock",
    }


def test_initialization_race_preserves_file_created_by_another_writer(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    link = os.link

    def another_writer(source, destination):
        path.write_text('{"paths":{"library":"other-writer"}}')
        return link(source, destination)

    monkeypatch.setattr(os, "link", another_writer)
    assert Config.load(path).getPath("library") == Path("other-writer")
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("settings", [None, [], {"level": "invalid"}, {"level": 20}, {"file": "elsewhere"}])
def test_logging_settings_are_validated_before_update(tmp_path, settings):
    config = Config.load(tmp_path / "config.json")
    before = config.toDict()
    with pytest.raises(ValueError, match="logging"):
        config.update({"logging": settings})
    assert config.toDict() == before


def test_legacy_config_gains_logging_defaults_without_rewrite(tmp_path):
    path = tmp_path / "config.json"
    original = '{"paths":{"library":"library"}}'
    path.write_text(original)
    config = Config.load(path)
    assert config.getPath("logs") == Path("logs")
    assert config.getPath("state") == Path("state.json")
    settings = config.getLoggingSettings()
    settings["level"] = "DEBUG"
    assert config.getLoggingSettings() == {"level": "INFO"}
    assert path.read_text() == original
    assert list(tmp_path.iterdir()) == [path]


def test_revision_hashes_raw_bytes_and_missing_file_is_none(tmp_path):
    path = tmp_path / "config.json"
    assert Config.revision(path) is None
    path.write_bytes(b'{"paths": {"library": "raw"}}\r\n')
    assert Config.revision(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_config_lock_is_nonblocking_and_shared_by_save(tmp_path):
    config = Config.load(tmp_path / "config.json")
    lockFile = tmp_path / ".config.json.lock"
    with Config.lockFile(config.configFile):
        with pytest.raises(OSError, match="another writer"):
            with Config.lockFile(config.configFile):
                pytest.fail("a second lock must not be granted")
        with pytest.raises(OSError, match="another writer"):
            config.save()
    assert lockFile.exists()
    assert stat.S_IMODE(lockFile.stat().st_mode) == 0o600
    config.save()
    assert stat.S_IMODE(config.configFile.stat().st_mode) == 0o600


def test_save_with_expected_revision_is_compare_and_swap(tmp_path):
    config = Config.load(tmp_path / "config.json")
    revision = Config.revision(config.configFile)
    assert revision is not None
    config.update({"paths": {"library": "next"}})
    config.save(expectedRevision=revision)
    assert Config.load(config.configFile).getPath("library") == Path("next")

    stale = Config.revision(config.configFile)
    config.update({"paths": {"library": "stale"}})
    config.configFile.write_text('{"paths": {"library": "external"}}', encoding="utf-8")
    with pytest.raises(ValueError, match="expected revision"):
        config.save(expectedRevision=stale)
    assert "external" in config.configFile.read_text()


def test_save_expected_revision_none_requires_an_absent_file(tmp_path):
    path = tmp_path / "config.json"
    Config(path, Config.defaults()).save(expectedRevision=None)
    assert path.exists()
    with pytest.raises(ValueError, match="expected revision"):
        Config(path, Config.defaults()).save(expectedRevision=None)


def test_save_rechecks_revision_after_the_temporary_file_is_written(tmp_path, monkeypatch):
    config = Config.load(tmp_path / "config.json")
    revision = Config.revision(config.configFile)
    config.update({"paths": {"library": "mine"}})
    external = '{"paths": {"library": "external"}}'
    realFsync = os.fsync

    def editBeforePublication(fd):
        config.configFile.write_text(external, encoding="utf-8")
        return realFsync(fd)

    monkeypatch.setattr(os, "fsync", editBeforePublication)
    with pytest.raises(ValueError, match="expected revision"):
        config.save(expectedRevision=revision)
    assert config.configFile.read_text(encoding="utf-8") == external
    assert {path.name for path in tmp_path.iterdir()} == {
        config.configFile.name, f".{config.configFile.name}.lock",
    }


def test_save_with_expected_absent_revision_never_overwrites_a_racing_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    config = Config(path, Config.defaults())
    external = '{"paths": {"library": "external"}}'
    realLink = os.link

    def competingWriter(source, destination):
        path.write_text(external, encoding="utf-8")
        return realLink(source, destination)

    monkeypatch.setattr(os, "link", competingWriter)
    with pytest.raises(ValueError, match="appeared"):
        config.save(expectedRevision=None)
    assert path.read_text(encoding="utf-8") == external
    assert {entry.name for entry in tmp_path.iterdir()} == {
        path.name, f".{path.name}.lock",
    }


class CustomHarness:
    """Opaque harness type used to prove explicit Config selection."""


def test_defaults_follow_an_explicit_custom_only_mapping():
    implementations = {CustomHarness.__name__: CustomHarness}

    assert Config.defaults(implementations)["harness"] == CustomHarness.__name__
    assert Config.defaults()["harness"] == "opencode"


def test_harness_selection_uses_an_explicit_mapping(tmp_path):
    path = tmp_path / "config.json"
    implementations = {CustomHarness.__name__: CustomHarness}
    config = Config.load(path, implementations=implementations)
    config.update(
        {"harness": CustomHarness.__name__},
        implementations=implementations,
    )

    assert config.harness == CustomHarness.__name__
    assert config.implementations == implementations

    before = config.toDict()
    with pytest.raises(ValueError, match="unknown harness"):
        config.update({"harness": "not-registered"})
    assert config.toDict() == before
