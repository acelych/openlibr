"""Explicit product settings replace application Config conversion."""

from pathlib import Path
import sys

import pytest

from openlibr.agent.exec import EnvironmentPolicy
from openlibr.agent.harness.entry import opencode


pytestmark = pytest.mark.unit


def policy(tmp_path):
    return EnvironmentPolicy(
        mode="host", tempRoot=tmp_path / "tmp", artifactDirectory=tmp_path / "artifacts",
    )


def test_settings_and_overrides_merge_without_application_config(tmp_path):
    native = tmp_path / "native.jsonc"
    native.write_text("{}")
    work = tmp_path / "configured-work"
    work.mkdir()
    database = tmp_path / "state" / "native.db"
    settings = {
        "executable": sys.executable,
        "configFile": str(native),
        "database": str(database),
        "workDirectory": str(work),
        "environment": {"OPENCODE_DISABLE_PROJECT_CONFIG": "true"},
    }
    runtime = opencode.buildRuntime(
        settings, None, {"model": "override/model"}, policy(tmp_path),
    )
    nativeSettings = runtime._config
    assert nativeSettings.configFile == native.resolve()
    assert nativeSettings.database == database.resolve()
    assert nativeSettings.workDirectory == work.resolve()
    assert nativeSettings.executable == sys.executable
    assert nativeSettings.model == "override/model"
    assert nativeSettings.promptMode == "append"
    assert nativeSettings.agent == "build"
    assert nativeSettings.alwaysOnFile is None
    assert nativeSettings.environment["OPENCODE_DISABLE_PROJECT_CONFIG"] == "true"
    assert not database.parent.exists()


def test_project_directory_and_nested_environment_override_settings(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    settings = {
        "workDirectory": tmp_path / "configured",
        "environment": {"A": "one", "B": "base"},
    }
    runtime = opencode.buildRuntime(
        settings, project, {"environment": {"B": "override"}},
        policy(tmp_path),
    )
    assert runtime._config.workDirectory == project
    assert runtime._config.environment == {"A": "one", "B": "override"}


@pytest.mark.parametrize(
    "settings,overrides,message",
    [
        ({"unexpected": 1}, {}, "Unknown opencode settings"),
        ({}, {"timeout": 45}, "Unknown opencode settings"),
        ({"workDirectory": 3}, {}, "workDirectory must be a nonempty path"),
        ({"environment": {"OPENCODE_DB": ""}}, {}, "OPENCODE_DB must not be empty"),
        ({"agent": ""}, {}, "agent must be a nonempty string"),
        ({"agent": None, "promptMode": "replace"}, {}, "explicit native agent"),
    ],
)
def test_invalid_explicit_settings_are_not_silently_ignored(tmp_path, settings, overrides, message):
    with pytest.raises(ValueError, match=message):
        opencode.buildRuntime(settings, None, overrides, policy(tmp_path))


def test_default_sandbox_policy_still_requires_an_explicit_native_source(tmp_path):
    with pytest.raises(ValueError, match="explicit model or native config"):
        opencode.buildRuntime({}, None, {})
    runtime = opencode.buildRuntime(
        {"executable": sys.executable, "model": "provider/model"},
        None, {}, policy(tmp_path),
    )
    assert runtime.status == "created"


def test_no_application_config_conversion_remains():
    assert not hasattr(opencode, "_configure")
    assert not hasattr(EnvironmentPolicy, "fromConfig")
    assert not hasattr(opencode, "Config")
