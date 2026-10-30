"""Configuration, generic harness calls, workflow entry points and CLI clients."""

from argparse import ArgumentParser, Namespace
from collections.abc import Sequence
import json
import os
from pathlib import Path
import shlex
import sys
from uuid import uuid4

import yaml

from ..agent.context import AlwaysOnContext, ContextBlock, ContextManifest, ContextPlan, StartupMessage
from ..agent.executor import AgentInvocation
from ..agent.submission import submit
from ..bootstrap import createExecutor, validateWorkflowResources
from ..config import Config
from ..harness.exec.environment import EnvironmentUnavailable
from ..logging import RunLog
from ..workflows.controller import WorkflowError
from ..workflows.ingest import addRequest, mergeRequest
from ..workflows.retrieve import askRequest
from .knowledge import seekExperience, seekTags, taskGet, taskSet
from .workflows import runAdd, runAsk


def main(argv: Sequence[str] | None = None) -> int:
    parser = ArgumentParser(
        prog="openlibr",
        description="OpenLibr library management; use a command's --help for details.",
    )
    parser.add_argument("--config", type=Path, help="OpenLibr JSON configuration")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")

    commands.add_parser("config", description="Initialize configuration and print its location")

    submission = commands.add_parser("submit", description="Submit to the current invocation's validation channel")
    payload = submission.add_mutually_exclusive_group()
    payload.add_argument("--json", dest="json_payload")
    payload.add_argument("--file", type=Path)

    add = commands.add_parser("add", description="Ingest text and referenced directories, or organize existing facts")
    add.add_argument("text", nargs="?", help="Text material to ingest")
    add.add_argument("--dir", action="append", default=[], metavar="PATH", help="Read-only material directory (repeatable)")
    add.add_argument("--merge", nargs="+", metavar="EXP-ID", help="Organize existing factual experiences instead of ingesting text")

    ask = commands.add_parser("ask", description="Find knowledge for a question")
    ask.add_argument("question")

    task = commands.add_parser("task", description="Read or submit the current Agent task")
    taskAction = task.add_mutually_exclusive_group(required=True)
    taskAction.add_argument("--get", action="store_true")
    taskAction.add_argument("--set", metavar="JSON")

    seek = commands.add_parser("seek", description="Read-only knowledge queries for the current Agent stage")
    seekAction = seek.add_mutually_exclusive_group(required=True)
    seekAction.add_argument("--tags", nargs="?", const="", metavar="TAG", help="List all tags, or experiences for TAG")
    seekAction.add_argument("--exp", metavar="EXP-ID", help="Render one experience")

    chat = commands.add_parser("chat", description="Execute through the generic harness contract")
    chat.add_argument("--harness")
    context = chat.add_mutually_exclusive_group()
    context.add_argument("--always-on")
    context.add_argument("--always-on-file", type=Path)
    chat.add_argument("--message", required=True)
    chat.add_argument("--session")
    chat.add_argument("--work-dir", type=Path)
    chat.add_argument("--timeout", type=float)
    chat.add_argument("--harness-option", action="append", default=[], metavar="NAME=JSON", help="Product-specific override, validated by its descriptor")
    chat.add_argument("--require-submission", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command in {"task", "seek"}:
            return _agentCommand(args)
        if args.command == "submit":
            text = args.json_payload if args.json_payload is not None else (
                args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
            )
            receipt = submit(dict(os.environ), json.loads(text))
            _writeYaml(receipt.toDict())
            return 0
        config = Config.load(args.config)
        if args.command == "config":
            _writeYaml({
                "configFile": str(config.configFile),
                "configDirectory": str(config.configDirectory),
            })
            return 0
        if args.command == "chat":
            with RunLog.open(config, "chat") as run:
                return _chat(args, config, run)
        if args.command == "add":
            return _add(args, config)
        if args.command == "ask":
            return _ask(args, config)
        # No top-level command list is printed; help belongs to each command.
        print(f"Configuration: {config.configFile}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, NotImplementedError, EnvironmentUnavailable, WorkflowError) as error:
        print(f"openlibr: {error}", file=sys.stderr)
        return 1


def _writeText(text: str) -> None:
    sys.stdout.write(text)
    if text and not text.endswith("\n"):
        sys.stdout.write("\n")


def _writeYaml(value) -> None:
    yaml.safe_dump(
        value, stream=sys.stdout, allow_unicode=True, sort_keys=False,
        default_flow_style=False, default_style='"', indent=2,
    )


def _agentCommand(args: Namespace) -> int:
    environment = dict(os.environ)
    if args.command == "task":
        if args.get:
            _writeText(taskGet(environment))
        else:
            try:
                payload = json.loads(args.set)
            except ValueError as error:
                raise ValueError(f"Invalid JSON for task --set: {error}") from error
            _writeText(taskSet(environment, payload))
        return 0
    if args.tags is not None:
        _writeText(seekTags(environment, None if args.tags == "" else args.tags))
    else:
        _writeText(seekExperience(environment, args.exp))
    return 0


def _add(args: Namespace, config: Config) -> int:
    if bool(args.text) == bool(args.merge):
        raise ValueError("add requires either text or --merge EXP-ID...")
    operation = "merge" if args.merge else "add"
    if operation == "merge" and args.dir:
        raise ValueError("--dir is only valid when ingesting text")
    request = mergeRequest(args.merge) if operation == "merge" else addRequest(args.text, args.dir)
    validateWorkflowResources(
        config, [Path(path) for path in request.materials], config.getPath("library"),
    )
    with RunLog.open(config, operation) as run:
        result = runAdd(config, request, run)
        _writeYaml({
            "status": result.status,
            "activity": result.activity,
            "action": result.action,
            "counts": result.counts,
            "reason": result.reason,
        })
        outcome = _workflowOutcome(result.status)
        run.finish(
            outcome,
            reason=None if outcome == "succeeded" else {"code": f"workflow_{outcome}"},
        )
        return 0 if outcome == "succeeded" else 1


def _ask(args: Namespace, config: Config) -> int:
    request = askRequest(args.question)
    validateWorkflowResources(config, protectedRoot=config.getPath("library"))
    with RunLog.open(config, "ask") as run:
        result = runAsk(config, request, run)
        if result.status == "succeeded" and result.answer is not None:
            _writeYaml(result.answer)
            run.finish("succeeded")
            return 0
        outcome = _workflowOutcome(result.status)
        print(f"openlibr: ask {outcome}: {result.reason or 'no answer submitted'}", file=sys.stderr)
        run.finish(outcome, reason={"code": f"workflow_{outcome}"})
        return 1


def _workflowOutcome(status: str) -> str:
    if status in {"succeeded", "incomplete", "failed", "cancelled"}:
        return status
    return "failed" if status in {"timed_out", "unsupported"} else "incomplete"


def _chat(args: Namespace, config: Config, run: RunLog) -> int:
    run.publish("running", activity="chat", action="assembling", trigger="request_received")
    overrides = {}
    for item in args.harness_option:
        key, separator, value = item.partition("=")
        if not separator or not key:
            raise ValueError("Expected --harness-option NAME=JSON")
        try:
            overrides[key] = json.loads(value)
        except json.JSONDecodeError:
            overrides[key] = value
    executor = createExecutor(config, args.harness, projectDirectory=args.work_dir, overrides=overrides)
    path = args.always_on_file
    if args.always_on is not None:
        text = args.always_on
    else:
        path = path if path is not None else config.getPath("alwaysOn")
        text = path.read_text(encoding="utf-8") if path else ""
    message = args.message
    if args.require_submission:
        message += "\nBefore finishing, submit your JSON result using " + shlex.join([
            sys.executable, "-m", "openlibr", "submit", "--json", '{"result":"your result"}',
        ]) + ". Replace the example JSON with your actual result. Fix any validation error in this session."
    plan = ContextPlan(
        uuid4().hex, "ready", None,
        AlwaysOnContext([ContextBlock(str(path or "argument"), None, "text", None, text)] if text else []),
        StartupMessage(message), ContextManifest([], [], []),
    )
    # Make the same source-tree CLI available to a child in another workdir.
    # Installed deployments work without this; no native-product names appear.
    environment = {}
    if args.require_submission:
        source = str(Path(__file__).resolve().parents[2])
        environment["PYTHONPATH"] = source + os.pathsep + os.environ.get("PYTHONPATH", "")
    run.publish("running", activity="chat", action="executing",
                current={"invocationId": plan.id}, trigger="invocation_prepared")
    run.logger(__name__, invocationId=plan.id).info(
        "Starting agent invocation", extra={"event": "invocation_started"})
    result = executor.run(AgentInvocation(
        plan.id, plan, sessionID=args.session, timeout=args.timeout,
        requireSubmission=args.require_submission,
        environment=environment,
    ))
    run.publish("running", activity="chat", action="result_received", current={
        "invocationId": result.invocationId, "runtimeStatus": result.status,
        "submitted": result.submitted, "complete": result.complete,
    }, trigger="invocation_finished")
    if result.complete:
        outcome, reason = "succeeded", None
    elif result.status == "succeeded":
        outcome, reason = "incomplete", {"code": "submission_missing"}
    elif result.status == "cancelled":
        outcome, reason = "cancelled", {"code": "cancelled"}
    else:
        outcome, reason = "failed", {"code": result.status}
    _writeYaml({
        "status": result.status, "sessionID": result.sessionID,
        "artifacts": {key: str(value) for key, value in result.artifacts.items()},
        "text": result.text, "error": result.error,
        "stderr": result.stderr,
        "submitted": result.submitted, "complete": result.complete,
        "submission": result.submission.toDict() if result.submission is not None else None,
    })
    run.finish(outcome, reason=reason)
    return 0 if result.complete else 1
