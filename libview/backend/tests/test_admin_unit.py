from __future__ import annotations

import os
import subprocess
import sys

import pytest

from libview.admin.paths import PathSafety
from libview.admin.version import VersionProbe

pytestmark = pytest.mark.unit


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


def test_configured_path_uses_process_cwd_not_the_config_directory(
    tmp_path, monkeypatch,
):
    config_directory = tmp_path / "config"
    config_directory.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)

    assert PathSafety.configuredPath("library") == work / "library"


@pytest.mark.parametrize("version", ["1.19.4", "1.19.5", "1.19.10"])
def test_version_probe_accepts_the_minimum_or_a_newer_version(
    monkeypatch, version,
):
    probe = VersionProbe()
    monkeypatch.setattr(
        probe, "_bounded",
        lambda command, timeout, env=None: subprocess.CompletedProcess(
            command, 0, f"{version}\n", "",
        ),
    )

    result = probe.check("tool", sys.executable, "1.19.4")

    assert result.status == "ready"
    assert result.detail == version


@pytest.mark.parametrize("version", ["1.19.3", "1.18.20"])
def test_version_probe_rejects_an_older_version(monkeypatch, version):
    probe = VersionProbe()
    monkeypatch.setattr(
        probe, "_bounded",
        lambda command, timeout, env=None: subprocess.CompletedProcess(
            command, 0, f"{version}\n", "",
        ),
    )

    result = probe.check("tool", sys.executable, "1.19.4")

    assert result.status == "unsupported"
    assert "1.19.4 or newer" in result.detail


@pytest.mark.parametrize(
    "version", ["1.19.4-rc.1", "1.19.4.1", "1.19.4+build", "opencode nightly"],
)
def test_version_probe_rejects_unstable_or_garbled_versions(
    monkeypatch, version,
):
    probe = VersionProbe()
    monkeypatch.setattr(
        probe, "_bounded",
        lambda command, timeout, env=None: subprocess.CompletedProcess(
            command, 0, f"{version}\n", "",
        ),
    )

    result = probe.check("tool", sys.executable, "1.19.4")

    assert result.status == "unavailable"
    assert "could not be determined" in result.detail


def test_version_probe_timeout_is_not_ready(monkeypatch):
    probe = VersionProbe()

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("probe-tool", 5.0)

    monkeypatch.setattr(probe, "_bounded", timeout)

    result = probe.check("tool", sys.executable, "1.2.3")

    assert result.status == "unavailable"
    assert "timed out" in result.detail
