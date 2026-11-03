"""Shared ask/add positional material validation at the public CLI boundary."""

import os

import pytest

from openlibr.cli import main as cli


pytestmark = pytest.mark.integration


@pytest.mark.parametrize("command", ["ask", "add"])
@pytest.mark.parametrize("kind,problem", [
    ("relative", "must be absolute"),
    ("missing", "does not exist"),
    ("pipe", "regular file or directory"),
    ("symlink", "symbolic link"),
])
def test_material_arguments_fail_before_configuration_or_execution(
    tmp_path, monkeypatch, capsys, command, kind, problem,
):
    path = tmp_path / "material"
    if kind == "relative":
        path = "relative/material.txt"
    elif kind == "pipe":
        os.mkfifo(path)
    elif kind == "symlink":
        target = tmp_path / "target"
        target.write_text("input", encoding="utf-8")
        path.symlink_to(target)

    def must_not_load(*args, **kwargs):
        raise AssertionError("invalid positional paths must fail before loading config")

    monkeypatch.setattr(cli.Config, "load", must_not_load)
    assert cli.main([command, "caller text", str(path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"第 1 段 {command}" in captured.err
    assert problem in captured.err


@pytest.mark.parametrize("command", ["ask", "add"])
def test_material_parser_accepts_mixed_absolute_file_and_directory_paths(tmp_path, command):
    file = tmp_path / "report with spaces.txt"
    file.write_text("input", encoding="utf-8")
    directory = tmp_path / "records"
    directory.mkdir()
    args = cli._buildParser().parse_args([command, "caller text", str(file), str(directory)])
    assert args.materials == [file, directory]
