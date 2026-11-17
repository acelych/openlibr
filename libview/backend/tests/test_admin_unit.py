from __future__ import annotations

import os
import subprocess

import pytest

from libview.admin.paths import PathSafety
from libview.admin.settings import Redaction
from libview.admin.version import VersionProbe
from openlibr.agent import ModelEntry, ProviderConfig, ProviderEntry

pytestmark = pytest.mark.unit


def test_redaction_nulls_environment_and_credential_fields():
    values = {
        "paths": {"library": "library"},
        "environment": {
            "common": {"API_TOKEN": "secret", "PLAIN": "value"},
        },
        "model": "provider/model",
        "agent": {"harness": {"provider": {"api_key_env": "API_TOKEN"}}},
    }
    redacted, fields = Redaction.apply(values)
    assert redacted["paths"]["library"] == "library"
    assert redacted["environment"]["common"]["API_TOKEN"] is None
    assert redacted["environment"]["common"]["PLAIN"] is None
    assert redacted["model"] == "provider/model"
    assert "environment.common.API_TOKEN" in fields
    assert "environment.common.PLAIN" in fields
    assert values["environment"]["common"]["API_TOKEN"] == "secret"


def test_provider_configuration_uses_the_map_shape():
    config = ProviderConfig({
        "cannbot": ProviderEntry(
            "http://127.0.0.1:8080/v1", "secret", (ModelEntry("model"),),
        ),
    })
    assert config.require("cannbot").gateway == "http://127.0.0.1:8080/v1"
    assert config.require("cannbot").models == (ModelEntry("model"),)

    with pytest.raises(ValueError, match="gateway"):
        ProviderEntry("ftp://example.test/v1", "secret")
    with pytest.raises(ValueError, match="api_key"):
        ProviderEntry("http://127.0.0.1:8080/v1", "")


def test_overlap_detects_equal_and_nested_paths(tmp_path):
    first = tmp_path / "library"
    second = tmp_path / "library" / "nested"
    third = tmp_path / "other"
    assert PathSafety.overlaps(first, first)
    assert PathSafety.overlaps(first, second)
    assert PathSafety.overlaps(second, first)
    assert not PathSafety.overlaps(first, third)


def test_version_probe_does_not_fall_back_to_the_host_path(tmp_path, monkeypatch):
    executable = tmp_path / "probe-tool"
    executable.write_text("#!/bin/sh\necho 1.2.3\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    result = VersionProbe().check("tool", executable.name, environment={})

    assert result.status == "missing"
    assert "requires PATH" in result.detail


def test_version_probe_uses_only_the_configured_path(tmp_path, monkeypatch):
    executable = tmp_path / "probe-tool"
    executable.write_text("#!/bin/sh\necho 1.2.3\n", encoding="utf-8")
    executable.chmod(0o755)
    probe = VersionProbe()
    monkeypatch.setattr(
        probe, "_bounded",
        lambda command, timeout, env=None: subprocess.CompletedProcess(
            command, 0, "1.2.3\n", "",
        ),
    )

    result = probe.check(
        "tool", executable.name, environment={"PATH": str(tmp_path)},
    )

    assert result.status == "ready"
    assert result.detail == "1.2.3"
    assert os.access(executable, os.X_OK)
