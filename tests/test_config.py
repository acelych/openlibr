"""Config initialization and resource semantics, using isolated user directories."""

import json
import os
from pathlib import Path
import stat

import pytest

from openlibr import Config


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
    assert config.getPath("library") == tmp_path / "my-library"
    assert "timeout" not in config.getHarnessSettings()
    assert path.read_text() == original


def test_removed_opencode_timeout_is_rejected_without_rewriting(tmp_path):
    path = tmp_path / "config.json"
    original = '{"harnesses": {"opencode": {"timeout": 30}}}\n'
    path.write_text(original)
    with pytest.raises(ValueError, match=r"harnesses\.opencode\.timeout"):
        Config.load(path)
    assert path.read_text() == original
    config = Config.load(tmp_path / "fresh.json")
    before = config.toDict()
    with pytest.raises(ValueError, match=r"harnesses\.opencode\.timeout"):
        config.update({"harnesses": {"opencode": {"timeout": 30}}})
    assert config.toDict() == before


@pytest.mark.parametrize("content", ["not JSON", "[]", '{"environment": []}', '{"unknown": 1}', '{"number": NaN}'])
def test_invalid_existing_config_is_reported_without_replacement(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(content)
    with pytest.raises(ValueError, match="Invalid OpenLibr configuration"):
        Config.load(path)
    assert path.read_text() == content


def test_paths_resolve_from_config_directory_not_cwd(monkeypatch, tmp_path):
    config = Config.load(tmp_path / "settings" / "config.json")
    monkeypatch.chdir(tmp_path)
    config.update({"paths": {"custom": "../resources", "home": "~/resource", "unused": None}})
    assert config.getPath("custom") == tmp_path / "resources"
    assert config.getPath("home") == Path.home() / "resource"
    assert config.getPath("unused") is None
    assert config.ensureDirectory("custom").is_dir()
    with pytest.raises(KeyError):
        config.getPath("typo")
    with pytest.raises(ValueError, match="not configured"):
        config.ensureDirectory("unused")


def test_config_location_cannot_redirect_itself(tmp_path):
    config = Config.load(tmp_path / "config.json")
    with pytest.raises(ValueError, match="configuration location"):
        config.update({"paths": {"configDirectory": "somewhere-else"}})
    assert config.configDirectory == tmp_path


def test_environment_scope_overrides_common_without_touching_process(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENLIBR_TEST_VARIABLE", "process")
    config = Config.load(tmp_path / "config.json")
    config.update({"environment": {
        "common": {"OPENLIBR_TEST_VARIABLE": "common", "SHARED": "value"},
        "opencode": {"OPENLIBR_TEST_VARIABLE": "scoped", "OPENCODE_PURE": "true"},
    }})
    assert config.getEnvironment("opencode") == {
        "OPENLIBR_TEST_VARIABLE": "scoped", "SHARED": "value", "OPENCODE_PURE": "true",
        "OPENCODE_DISABLE_PROJECT_CONFIG": "true",
    }
    assert config.getEnvironment("other")["OPENLIBR_TEST_VARIABLE"] == "common"
    assert os.environ["OPENLIBR_TEST_VARIABLE"] == "process"


def test_update_is_validated_before_application_and_getters_do_not_alias(tmp_path):
    config = Config.load(tmp_path / "config.json")
    before = config.toDict()
    with pytest.raises(ValueError, match="strings"):
        config.update({"paths": {"library": "changed"}, "environment": {"common": {"FLAG": True}}})
    assert config.toDict() == before
    exported = config.getHarnessSettings()
    exported["model"] = "changed/model"
    assert config.getHarnessSettings()["model"] is None
    config.update({"harnesses": {"opencode": {"model": "custom/model"}}})
    assert config.getHarnessSettings()["executable"] == "opencode"
    config.save()
    assert stat.S_IMODE(config.configFile.stat().st_mode) == 0o600
    assert Config.load(config.configFile).getHarnessSettings()["model"] == "custom/model"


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
    assert list(tmp_path.iterdir()) == [config.configFile]


def test_initialization_race_preserves_file_created_by_another_writer(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    link = os.link

    def another_writer(source, destination):
        path.write_text('{"paths":{"library":"other-writer"}}')
        return link(source, destination)

    monkeypatch.setattr(os, "link", another_writer)
    assert Config.load(path).getPath("library") == tmp_path / "other-writer"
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
    assert config.getPath("logs") == tmp_path / "logs"
    assert config.getPath("state") == tmp_path / "state.json"
    settings = config.getLoggingSettings()
    settings["level"] = "DEBUG"
    assert config.getLoggingSettings() == {"level": "INFO"}
    assert path.read_text() == original
    assert list(tmp_path.iterdir()) == [path]
