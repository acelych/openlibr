"""Startup branding and version selection without running Git or a model."""

from importlib.metadata import PackageNotFoundError
import subprocess
from types import SimpleNamespace

import pytest

from openlibr.cli import main as cli


pytestmark = pytest.mark.unit


def sourceRoot(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "openlibr" / "cli" / "main.py"))
    return tmp_path


@pytest.mark.parametrize("label", ["v0.1.0", "v0.1.0-2-gabcdef0", "v0.1.0-dirty"])
def test_source_version_comes_from_its_own_git_tags(tmp_path, monkeypatch, label):
    root = sourceRoot(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path.parent)

    def describe(command, **kwargs):
        assert command == [
            "git", "-C", str(root), "describe", "--tags", "--match", "v[0-9]*", "--dirty",
        ]
        assert kwargs == {"capture_output": True, "text": True, "timeout": 3}
        return SimpleNamespace(returncode=0, stdout=label + "\n")

    monkeypatch.setattr(cli.subprocess, "run", describe)
    monkeypatch.setattr(cli, "version", lambda name: pytest.fail("must prefer Git tags"))
    assert cli.CliApplication()._versionLabel() == label


def test_untagged_source_is_not_mislabeled_as_an_installed_release(tmp_path, monkeypatch):
    sourceRoot(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=128, stdout="",
    ))
    monkeypatch.setattr(cli, "version", lambda name: "9.9.9")
    assert cli.CliApplication()._versionLabel() == "unreleased"


@pytest.mark.parametrize("error", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 3)])
def test_git_probe_failure_falls_back_to_distribution_metadata(tmp_path, monkeypatch, error):
    sourceRoot(tmp_path, monkeypatch)

    def unavailable(*args, **kwargs):
        raise error

    monkeypatch.setattr(cli.subprocess, "run", unavailable)
    monkeypatch.setattr(cli, "version", lambda name: "0.1.0")
    assert cli.CliApplication()._versionLabel() == "v0.1.0"


def test_installed_version_uses_metadata_without_probing_unrelated_git(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "openlibr" / "cli" / "main.py"))
    monkeypatch.setattr(cli.subprocess, "run", lambda *args, **kwargs: pytest.fail("no source Git"))

    def metadata(name):
        assert name == "openlibr"
        return "0.1.0"

    monkeypatch.setattr(cli, "version", metadata)
    assert cli.CliApplication()._versionLabel() == "v0.1.0"


def test_uninstalled_source_without_git_is_unreleased(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "openlibr" / "cli" / "main.py"))

    def missing(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(cli, "version", missing)
    assert cli.CliApplication()._versionLabel() == "unreleased"


def test_banner_uses_pyfiglet_and_the_selected_version(monkeypatch):
    from pyfiglet import figlet_format

    monkeypatch.setattr(cli.CliApplication, "_versionLabel", lambda self: "v0.1.0")
    assert cli.CliApplication()._versionBanner() == (
        figlet_format("OpenLibr", font="small").rstrip()
        + "\n\nv0.1.0 | Facts first. Knowledge that evolves.\n\n"
    )
