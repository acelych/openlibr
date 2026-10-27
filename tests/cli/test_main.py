"""The CLI is runnable locally and does not advertise working operations."""

from openlibr.cli.main import main


def test_entry_point_reports_skeleton(capsys):
    assert main([]) == 0
    assert "not implemented" in capsys.readouterr().out
