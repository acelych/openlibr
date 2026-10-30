"""Shared configuration is the source of typed harness settings."""

from pathlib import Path

import pytest

from openlibr import Config
from openlibr.harness.entry.opencode import _configure


pytestmark = pytest.mark.integration


def test_resources_environment_and_settings_reach_factory(tmp_path):
    native_file = tmp_path / "native.jsonc"
    native_file.write_text("{}")
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"opencodeConfig": "native.jsonc", "workDirectory": "work", "opencodeDatabase": "state/native.db"},
        "environment": {"opencode": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"}},
        "harnesses": {"opencode": {"executable": "my-opencode", "timeout": 45}},
    })
    native = _configure(config, None, {})
    assert native.configFile == native_file
    assert native.database == tmp_path / "state" / "native.db"
    assert native.workDirectory == tmp_path / "work"
    assert native.executable == "my-opencode"
    assert native.timeout == 45
    assert native.promptMode == "append"
    assert native.alwaysOnFile is None
    assert native.environment["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    assert not native.workDirectory.exists()
    assert not native.database.parent.exists()


def test_prompt_mode_and_agents_file_are_configurable(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({
        "paths": {"opencodeAlwaysOn": "context/custom-AGENTS.md"},
        "harnesses": {"opencode": {"promptMode": "replace"}},
    })
    native = _configure(config, None, {})
    assert native.promptMode == "replace"
    assert native.alwaysOnFile == tmp_path / "context" / "custom-AGENTS.md"
    append = _configure(config, None, {"promptMode": "append"})
    assert append.promptMode == "append"
    assert append.alwaysOnFile == native.alwaysOnFile
    with pytest.raises(ValueError, match="promptMode"):
        _configure(config, None, {"promptMode": "invalid"})


def test_explicit_native_environment_paths_override_named_defaults(tmp_path):
    config = Config.load(tmp_path / "config.json")
    config.update({"environment": {"common": {"OPENCODE_DB": "shared.db"}, "opencode": {"OPENCODE_DB": "specific.db", "PWD": "configured-work"}}})
    native = _configure(config, None, {})
    assert native.database == tmp_path / "specific.db"
    assert native.workDirectory == tmp_path / "configured-work"
    memory = _configure(Config(tmp_path / "memory.json", {"environment": {"opencode": {"OPENCODE_DB": ":memory:"}}}), None, {})
    assert memory.database is None
    assert memory.environment["OPENCODE_DB"] == ":memory:"


def test_call_overrides_do_not_change_persistent_configuration(tmp_path):
    config = Config.load(tmp_path / "config.json")
    native = _configure(config, tmp_path / "project", {"model": "override/model"})
    assert native.model == "override/model"
    assert native.workDirectory == tmp_path / "project"
    assert config.getHarnessSettings()["model"] is None


@pytest.mark.parametrize("settings", [{"timeout": True}, {"unexpected": 1}, {"agent": None}])
def test_invalid_harness_options_are_not_silently_ignored(tmp_path, settings):
    config = Config.load(tmp_path / "config.json")
    config.update({"harnesses": {"opencode": settings}})
    with pytest.raises(ValueError, match="opencode"):
        _configure(config, None, {})
