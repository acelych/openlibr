"""CLI query parsing, unified terminal rendering and receipt snapshots."""

from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
from threading import Event

import pytest
import yaml

from openlibr.cli import main as mainModule
from openlibr.cli.knowledge import WorkflowClientError, runQuery
from openlibr.cli.main import CliApplication, main
from openlibr.core import RelationType, Tag, TagAssociation
from openlibr.storage.library import KnowledgeLibrary, LibraryGitError
from openlibr.workflows.channel import WorkflowChannel
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowController, WorkflowError, WorkflowRequest, WorkflowTask,
)


pytestmark = pytest.mark.integration


ROOT_RESPONSE = {
    "kind": "history",
    "source": {"kind": "commit", "short": "a" * 8},
    "records": [{"commit": "aaaaaaaa", "parent": None, "changes": []}],
}


@pytest.mark.parametrize("argv,command", [
    (["add", "--help", "@", "hist"], "add"),
    (["ask", "-h", "@", "seek", "--tag"], "ask"),
    (["task", "--help", "@", "hist"], "task"),
    (["config", "--help", "@", "hist"], "config"),
])
def test_help_with_a_chain_is_rejected_at_the_common_entry(argv, command, monkeypatch, capsys):
    def must_not_load(*args, **kwargs):
        raise AssertionError("help-chain rejection must precede configuration or execution")

    monkeypatch.setattr(mainModule.Config, "load", must_not_load)
    assert main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"第 1 段 {command}" in captured.err
    assert "帮助" in captured.err


def test_terminal_serialization_failure_has_no_partial_stdout(monkeypatch, capsys):
    monkeypatch.setattr(
        mainModule, "runQuery", lambda *args: {"first": "valid", "bad": object()},
    )
    assert main(["seek", "--exp", "f", "@", "hist"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 2 段 hist" in captured.err
    assert "YAML" in captured.err


def test_single_query_returns_one_yaml_document_from_the_terminal_sink(monkeypatch, capsys):
    calls = []

    def fake(environment, chain):
        calls.append(chain)
        return ROOT_RESPONSE

    monkeypatch.setattr(mainModule, "runQuery", fake)
    assert main(["seek", "--tag", "packing"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert yaml.safe_load(captured.out) == ROOT_RESPONSE
    assert calls == [[{"command": "seek", "mode": "tag", "value": "packing"}]]


def test_whole_chain_is_one_request_and_only_the_terminal_result_is_rendered(monkeypatch, capsys):
    calls = []

    def fake(environment, chain):
        calls.append(chain)
        return ROOT_RESPONSE

    monkeypatch.setattr(mainModule, "runQuery", fake)
    assert main(["trace", "abc123", "@", "seek", "--exp", "e", "@", "hist", "2"]) == 0
    captured = capsys.readouterr()
    assert yaml.safe_load(captured.out) == ROOT_RESPONSE
    assert len(calls) == 1
    assert calls[0] == [
        {"command": "trace", "hash": "abc123"},
        {"command": "seek", "mode": "exp", "value": "e"},
        {"command": "hist", "limit": 2},
    ]


@pytest.mark.parametrize("argv,stage,command", [
    (["hist", "@", "seek", "--exp", "e"], 1, "hist"),
    (["seek", "--tag", "x", "@", "seek", "--exp", "e"], 2, "seek"),
    (["hist", "1", "@", "hist", "2"], 1, "hist"),
    (["trace", "abc"], 1, "trace"),
    (["seek", "--tag", "x", "@", "trace", "abc"], 2, "trace"),
])
def test_type_errors_are_rejected_before_any_query(monkeypatch, capsys, argv, stage, command):
    def must_not_run(*args, **kwargs):
        raise AssertionError("query must not run")

    monkeypatch.setattr(mainModule, "runQuery", must_not_run)
    assert main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"第 {stage} 段 {command}" in captured.err


@pytest.mark.parametrize("argv,problem", [
    (["seek", "--tags"], "seek"),
    (["seek", "--tag", ""], "Tag"),
    (["hist", "0"], "hist"),
    (["hist", "not-a-number"], "hist"),
    (["trace", "#abc"], "trace"),
])
def test_option_value_errors_are_located_without_echoing_inputs(monkeypatch, capsys, argv, problem):
    def must_not_run(*args, **kwargs):
        raise AssertionError("query must not run")

    monkeypatch.setattr(mainModule, "runQuery", must_not_run)
    assert main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 1 段" in captured.err
    assert problem in captured.err


def test_unknown_second_segment_keeps_its_stage(monkeypatch, capsys):
    def must_not_run(*args, **kwargs):
        raise AssertionError("query must not run")

    monkeypatch.setattr(mainModule, "runQuery", must_not_run)
    assert main(["seek", "--tag", "x", "@", "bogus", "secret-value"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 2 段" in captured.err
    assert "secret-value" not in captured.err


def test_tag_at_is_a_literal_tag_while_standalone_at_separates(monkeypatch, capsys):
    calls = []

    def fake(environment, chain):
        calls.append(chain)
        return ROOT_RESPONSE

    monkeypatch.setattr(mainModule, "runQuery", fake)
    assert main(["seek", "--tag=@"]) == 0
    capsys.readouterr()
    assert calls == [[{"command": "seek", "mode": "tag", "value": "@"}]]


def test_add_text_containing_at_never_enters_query_parsing(tmp_path, monkeypatch, capsys):
    seen = {}

    def fakeAdd(self, args, config):
        seen["text"] = args.text
        return {"text": args.text}

    def must_not_query(*args, **kwargs):
        raise AssertionError("add must not enter the query pipeline")

    monkeypatch.setattr(mainModule.CliApplication, "_add", fakeAdd)
    monkeypatch.setattr(mainModule, "runQuery", must_not_query)
    config = tmp_path / "config.json"
    assert main(["--config", str(config), "add", "mail a@b"]) == 0
    assert seen["text"] == "mail a@b"
    assert yaml.safe_load(capsys.readouterr().out) == {"text": "mail a@b"}


@pytest.mark.parametrize("command", [
    None, "config", "add", "ask", "task", "seek", "hist", "trace", "chat",
])
def test_help_is_plain_text_from_the_terminal_sink_without_loading_config(
    command, monkeypatch, capsys,
):
    def must_not_load(*args, **kwargs):
        raise AssertionError("explicit help must not load configuration")

    monkeypatch.setattr(mainModule.Config, "load", must_not_load)
    monkeypatch.setenv("FORCE_COLOR", "1")
    argv = [command, "--help"] if command else ["--help"]
    assert main(argv) == 0
    captured = capsys.readouterr()
    prefix = f"usage: openlibr {command}" if command else "usage: openlibr"
    assert captured.out.startswith(prefix)
    assert captured.out.endswith("\n")
    assert "\x1b" not in captured.out
    assert "\\n" not in captured.out
    assert "\\e[" not in captured.out
    assert "db-query" not in captured.out
    assert captured.err == ""
    if command is None:
        assert "Initialize configuration and print its location" in captured.out
        assert "Find knowledge for a question" in captured.out
        assert '  openlibr add "' in captured.out
        assert "openlibr COMMAND --help" in captured.out


@pytest.mark.parametrize("command", ["add", "ask"])
def test_business_help_appends_its_english_caller_resource(command, monkeypatch, capsys):
    def must_not_load(*args, **kwargs):
        raise AssertionError("help must not load configuration or start a workflow")

    monkeypatch.setattr(mainModule.Config, "load", must_not_load)
    resource = Path(mainModule.__file__).resolve().parents[1] / "prompts" / f"caller-{command}.md"
    guidance = resource.read_text(encoding="utf-8").strip()
    assert main([command, "--help"]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith(f"usage: openlibr {command}")
    assert captured.out.endswith(guidance + "\n")
    assert captured.out.count(guidance) == 1
    assert "existing absolute" in guidance
    assert not any("\u3400" <= char <= "\u9fff" for char in captured.out)
    assert captured.err == ""


@pytest.mark.parametrize("argv", [
    ["--help"], ["chat", "--help"], ["seek", "--help"], ["task", "--help"],
])
def test_other_help_neither_reads_nor_includes_caller_guidance(
    argv, tmp_path, monkeypatch, capsys,
):
    import openlibr.prompts as prompts

    monkeypatch.setattr(prompts, "_SOURCE_ROOT", tmp_path)
    assert main(argv) == 0
    captured = capsys.readouterr()
    assert "## Recording experience" not in captured.out
    assert "## Finding relevant experience" not in captured.out
    assert captured.err == ""


def test_missing_caller_help_resource_fails_without_partial_output(tmp_path, monkeypatch, capsys):
    import openlibr.prompts as prompts

    source = Path(mainModule.__file__).resolve().parents[1] / "prompts" / "caller-add.md"
    (tmp_path / "caller-add.md").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(prompts, "_SOURCE_ROOT", tmp_path)
    assert main(["ask", "--help"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "caller-ask.md" in captured.err
    assert "第 1 段 ask" in captured.err


def test_http_query_error_is_structured_and_has_no_partial_output(tmp_path, capsys):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        with pytest.raises(WorkflowClientError) as error:
            runQuery(environment, [{"command": "seek", "mode": "exp", "value": "missing"}])
        assert error.value.stage == 1
        assert error.value.command == "seek"
        assert "Unknown experience" in str(error.value)


def test_query_does_not_mutate_working_tree_or_checkpoint(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()
    before = library.contents()
    checkpoints = []

    controller = WorkflowController(
        library, WorkflowRequest("merge", mergeIds=("f",)),
        persist=lambda checkpoint: checkpoints.append(deepcopy(checkpoint)),
    )
    baseline = deepcopy(controller.checkpoint())
    result = controller.query([{"command": "seek", "mode": "tags"}])
    assert result["tags"] == []
    assert library.contents() == before
    assert controller.checkpoint() == baseline
    assert checkpoints == []


def test_trace_query_returns_historical_instances_and_passes_version_to_hist(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "Current", "cue": "C", "conclusion": "X"})
    historical = library.graph.__class__()
    historical.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "Old", "cue": "Old cue", "conclusion": "X"})
    seen = {}

    def resolve(value):
        seen["resolved"] = value
        return "b" * 40

    def readVersion(commit):
        seen["read"] = commit
        return historical

    def history(target, limit=1, startCommit=None, visible=None):
        seen.update(target=target, limit=limit, startCommit=startCommit, visible=visible)
        return [{"commit": "bbbbbbbb", "parent": None, "changes": []}]

    library.resolveCommit = resolve
    library.readVersion = readVersion
    library.history = history
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    result = controller.query([
        {"command": "trace", "hash": "bbbbbbbb"},
        {"command": "seek", "mode": "exp", "value": "f"},
        {"command": "hist", "limit": 3},
    ])
    assert result["kind"] == "history"
    assert result["source"] == {"kind": "commit", "short": "b" * 8}
    assert seen["resolved"] == "bbbbbbbb"
    assert seen["read"] == "b" * 40
    assert seen["startCommit"] == "b" * 40
    assert seen["limit"] == 3
    assert seen["target"] is historical.getExperience("f")
    assert callable(seen["visible"])
    assert seen["visible"](historical.getExperience("f")) is True


def test_history_gate_uses_the_current_phase_predicate(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "F", "cue": "C", "conclusion": "X"})
    library.graph.createExperienceBuilder().createDerived("d", {
        "title": "SECRET", "cue": "SC", "conclusion": "SC", "desc": "SECRET",
    })
    seen = {}

    def history(target, limit=1, startCommit=None, visible=None):
        seen["visible"] = visible
        return []

    library.history = history
    controller = WorkflowController(library, WorkflowRequest("merge", mergeIds=("f",)))
    controller.query([{"command": "hist", "limit": 1}])
    visible = seen["visible"]
    assert visible(library.graph.getExperience("f")) is True
    assert visible(library.graph.getExperience("d")) is False


def test_missing_object_fails_before_history_and_old_version_can_be_traced(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    historical = library.graph.__class__()
    historical.createExperienceBuilder().createFactual("gone", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "Gone", "cue": "C", "conclusion": "X"})
    library.resolveCommit = lambda value: "c" * 40
    library.readVersion = lambda commit: historical
    library.history = lambda target, limit=1, startCommit=None, visible=None: [
        {"commit": "dddddddd", "parent": None,
         "changes": [{"kind": "deleted", "id": "gone"}]},
    ]
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with pytest.raises(WorkflowError) as error:
        controller.query([{"command": "seek", "mode": "exp", "value": "gone"}])
    assert error.value.stage == 1 and error.value.command == "seek"
    records = controller.query([{"command": "hist", "limit": 1}])["records"]
    assert records[0]["changes"][0]["kind"] == "deleted"
    result = controller.query([
        {"command": "trace", "hash": "c" * 40},
        {"command": "seek", "mode": "exp", "value": "gone"},
    ])
    assert result["experience"].title == "Gone"


def test_receipt_next_task_snapshot_survives_task_advance_and_recovery(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    holder = {}

    def persist(checkpoint):
        holder["checkpoint"] = deepcopy(checkpoint)

    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"), persist=persist,
    )
    facts = {"facts": [
        {"title": "T1", "cue": "C", "conclusion": "X",
         "facts": {"environment": [], "background": "", "process": "", "results": []}},
        {"title": "T2", "cue": "C", "conclusion": "X",
         "facts": {"environment": [], "background": "", "process": "", "results": []}},
    ]}
    firstTask = controller.task()
    receipt = controller.submit(facts, firstTask.taskId)
    expected = receipt.toDict()
    assert expected["nextTask"]["action"] == "tag_fact"

    nextTask = controller.task()
    controller.submit({"expId": nextTask.itemId, "connect": []}, nextTask.taskId)
    laterTask = controller.task()
    assert laterTask is not None
    assert laterTask.taskId != expected["nextTask"]["taskId"]
    assert controller.submit(facts, firstTask.taskId).toDict() == expected

    recovered = WorkflowController.recover(
        KnowledgeLibrary(tmp_path / "library"),
        WorkflowRequest("add", text="raw"), holder["checkpoint"],
    )
    replayed = recovered.submit(facts, firstTask.taskId).toDict()
    assert replayed == expected
    assert replayed["nextTask"]["taskId"] == expected["nextTask"]["taskId"]


def _commit(library, message):
    library.save()
    marker = library.finalizeIteration({
        "baseVersion": library.version(),
        "snapshot": library.serialize(),
        "message": message,
    })
    assert marker["commit"]
    return marker["commit"]


def test_real_history_reaches_the_cli_as_structured_yaml(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "First", "cue": "C", "conclusion": "X"})
    first = _commit(library, "first")
    library.graph.updateExperience("f", {"title": "Second"})
    second = _commit(library, "second")
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))

    with WorkflowChannel("invocation", controller) as channel:
        environment = channel.environment()
        result = runQuery(environment, [{"command": "hist", "limit": 1}])
        assert result["records"][0]["commit"] == second[:8]
        assert result["records"][0]["changes"][0]["id"] == "f"
        traced = runQuery(environment, [
            {"command": "trace", "hash": first[:8]},
            {"command": "seek", "mode": "exp", "value": "f"},
        ])
        assert traced["source"]["short"] == first[:8]
        assert traced["experience"]["title"] == "First"


def test_server_validates_the_whole_chain_before_reading_a_version(tmp_path):
    library = KnowledgeLibrary(tmp_path / "library")
    seen = []

    def resolve(value):
        seen.append(value)
        return "d" * 40

    library.resolveCommit = resolve
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with pytest.raises(WorkflowError) as error:
        controller.query([
            {"command": "trace", "hash": "dddddddd"},
            {"command": "bogus"},
        ])
    assert error.value.stage == 2
    assert error.value.command == "bogus"
    assert seen == []


def test_main_renders_the_loopback_query_result_once(tmp_path, monkeypatch, capsys):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "Title", "cue": "Cue", "conclusion": "X"})
    library.graph.updateTagAssociations("f", [], [
        TagAssociation(Tag("tag-topic", "topic"), RelationType.Association, "reason"),
    ], [])
    library.save()
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with WorkflowChannel("invocation", controller) as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        assert main(["seek", "--exp", "missing"]) == 1
        failed = capsys.readouterr()
        assert failed.out == ""
        assert "第 1 段 seek" in failed.err
        assert main(["seek", "--tag", "topic"]) == 0
    captured = capsys.readouterr()
    document = yaml.safe_load(captured.out)
    assert document["kind"] == "tag"
    assert document["source"]["kind"] == "working"
    assert document["tag"] == {"id": "tag-topic", "name": "topic"}
    assert document["experiences"] == [{"id": "f", "title": "Title", "cue": "Cue"}]
    assert captured.err == ""


def test_help_is_rejected_inside_a_multi_segment_chain(monkeypatch, capsys):
    def must_not_run(*args, **kwargs):
        raise AssertionError("query must not run")

    monkeypatch.setattr(mainModule, "runQuery", must_not_run)
    assert main(["hist", "@", "seek", "--help"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 2 段 seek" in captured.err
    assert "帮助" in captured.err


def test_tag_without_value_before_at_is_an_empty_segment_error(monkeypatch, capsys):
    def must_not_run(*args, **kwargs):
        raise AssertionError("query must not run")

    monkeypatch.setattr(mainModule, "runQuery", must_not_run)
    assert main(["seek", "--tag", "@"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 2 段" in captured.err
    assert "空查询段" in captured.err


def test_single_command_errors_use_stage_one(tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text("broken", encoding="utf-8")
    assert main(["--config", str(path), "config"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "第 1 段 config" in captured.err


def test_task_handler_returns_domain_types(tmp_path, monkeypatch):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    with WorkflowChannel("invocation", controller) as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        application = CliApplication()
        task = application._taskCommand(Namespace(get=True, set=None))
        assert isinstance(task, WorkflowTask)
        receipt = application._taskCommand(Namespace(
            get=False,
            set=json.dumps({"abstract": "Answer.", "reference": []}),
        ))
        assert isinstance(receipt, SubmissionResult)
        assert receipt.stateComplete


@pytest.mark.parametrize("error,fatalName", [
    (LibraryGitError("Git command failed: boom"), "LibraryGitError"),
    (RuntimeError("boom runtime"), "RuntimeError"),
])
def test_hist_internal_failure_is_fatal_with_stage_and_cause(
    tmp_path, error, fatalName,
):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()

    def history(target, limit=1, startCommit=None, visible=None):
        raise error

    library.history = history
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        environment = channel.environment()
        with pytest.raises(WorkflowClientError) as failure:
            runQuery(environment, [
                {"command": "seek", "mode": "exp", "value": "f"},
                {"command": "hist", "limit": 1},
            ])
        assert failure.value.stage == 2
        assert failure.value.command == "hist"
        assert str(error) in str(failure.value)
        assert stop.is_set()
        assert channel.fatalReason == fatalName


def test_fatal_hist_error_reaches_stderr_with_stage_and_cause(
    tmp_path, monkeypatch, capsys,
):
    library = KnowledgeLibrary(tmp_path / "library")
    library.graph.createExperienceBuilder().createFactual("f", {
        "environment": [], "background": "b", "process": "p", "results": [],
    }, {"title": "T", "cue": "C", "conclusion": "X"})
    library.save()

    def history(target, limit=1, startCommit=None, visible=None):
        raise LibraryGitError("Git command failed: boom")

    library.history = history
    controller = WorkflowController(library, WorkflowRequest("ask", question="q"))
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        assert main(["seek", "--exp", "f", "@", "hist"]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "第 2 段 hist" in captured.err
        assert "Git command failed: boom" in captured.err
        assert stop.is_set()


def test_task_submit_io_failure_keeps_task_set_operation(
    tmp_path, monkeypatch, capsys,
):
    def diskFull(checkpoint):
        raise OSError("disk full")

    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(
        library, WorkflowRequest("ask", question="q"), persist=diskFull,
    )
    stop = Event()
    with WorkflowChannel("invocation", controller, cancellation=stop) as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        assert main(["task", "--get"]) == 0
        capsys.readouterr()
        payload = json.dumps({"abstract": "Answer.", "reference": []})
        assert main(["task", "--set", payload]) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "第 1 段 task --set" in captured.err
        assert "disk full" in captured.err
        assert stop.is_set()


def test_task_set_reports_invalid_tag_name_without_consuming_task(
    tmp_path, monkeypatch, capsys,
):
    library = KnowledgeLibrary(tmp_path / "library")
    controller = WorkflowController(
        library, WorkflowRequest("add", text="raw"),
    )
    task = controller.task()
    controller.submit({"facts": [{
        "title": "T", "cue": "C", "conclusion": "X",
        "facts": {
            "environment": [], "background": "", "process": "", "results": [],
        },
    }]}, task.taskId)
    tagTask = controller.task()
    assert tagTask.action == "tag_fact"

    with WorkflowChannel("invocation", controller) as channel:
        for name, value in channel.environment().items():
            monkeypatch.setenv(name, value)
        assert main(["task", "--get"]) == 0
        capsys.readouterr()
        payload = json.dumps({
            "expId": tagTask.itemId,
            "connect": [{
                "tag": "invalid name",
                "relation": "Association",
                "reason": "reason",
            }],
        })
        assert main(["task", "--set", payload]) == 1
        captured = capsys.readouterr()

    assert captured.out == ""
    assert "第 1 段 task --set" in captured.err
    assert "Tag names must not contain whitespace" in captured.err
    assert controller.task().taskId == tagTask.taskId
    assert library.graph.getAllTags() == []


def _ast_tree(relative):
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    return ast.parse((root / relative).read_text(encoding="utf-8"))


_ALLOWED_MODULE_FUNCTIONS = {
    "__init__.py": set(),
    "knowledge.py": {"taskGet", "taskSet", "runQuery"},
    "main.py": {"main"},
    "workflows.py": {"runAdd", "runAsk"},
}


def _parent_map(tree):
    import ast

    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _locate_owner(tree, node):
    import ast

    parents = _parent_map(tree)
    className = None
    function = None
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.ClassDef) and className is None:
            className = node.name
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and function is None:
            function = node
    return className, function


def _inside_class(parents, node, className):
    import ast

    current = parents.get(node)
    while current is not None:
        if isinstance(current, ast.ClassDef) and current.name == className:
            return True
        current = parents.get(current)
    return False


def _module_level_function_names(tree):
    import ast

    parents = _parent_map(tree)
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        current = parents.get(node)
        while current is not None:
            if isinstance(current, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                break
            current = parents.get(current)
        else:
            names.add(node.name)
    return names


@pytest.mark.unit
def test_cli_module_function_ownership_is_exact():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "openlibr" / "cli"
    found = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = _module_level_function_names(tree)
        assert not any(name.startswith("_") for name in names), path
        found[path.name] = names
    assert found == _ALLOWED_MODULE_FUNCTIONS


@pytest.mark.unit
def test_only_terminal_outlet_writes_or_serializes_yaml():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "openlibr" / "cli"
    yamlFiles = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        parents = _parent_map(tree)
        if any(
            (
                isinstance(node, ast.Import)
                and any(alias.name == "yaml" for alias in node.names)
            ) or (
                isinstance(node, ast.ImportFrom) and node.module == "yaml"
            )
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ):
            yamlFiles.append(path.name)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "yaml"
            ):
                assert _inside_class(parents, node, "TerminalOutlet"), (
                    path, node.lineno,
                )
            sensitive = False
            if isinstance(node, ast.Attribute):
                if node.attr in {"safe_dump", "dump"}:
                    sensitive = True
                if (
                    node.attr in {"stdout", "stderr"}
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "sys"
                ):
                    sensitive = True
                if (
                    path.name == "main.py"
                    and node.attr == "dumps"
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "json"
                ):
                    sensitive = True
            elif isinstance(node, ast.Name) and node.id == "print":
                sensitive = True
            if sensitive:
                className, _function = _locate_owner(tree, node)
                assert className == "TerminalOutlet", (path, node.lineno)
    assert yamlFiles == ["main.py"]


@pytest.mark.parametrize("relative", [
    "openlibr/cli/knowledge.py",
    "openlibr/workflows/channel.py",
    "openlibr/workflows/controller.py",
    "openlibr/workflows/runner.py",
])
@pytest.mark.unit
def test_lower_layers_have_no_terminal_rendering(relative):
    import ast

    tree = _ast_tree(relative)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "yaml" for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            assert node.module != "yaml"
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "print"
            if isinstance(node.func, ast.Attribute):
                assert node.func.attr not in {"safe_dump", "dump"}
                if node.func.attr == "stdout":
                    assert not (
                        isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "sys"
                    )
