"""Configuration, generic harness calls, descriptor options and live submission."""

from argparse import ArgumentParser, Namespace
from collections.abc import Sequence
import json
import os
from pathlib import Path
import shlex
import sys
from uuid import uuid4

from ..agent.context import AlwaysOnContext, ContextBlock, ContextManifest, ContextPlan, StartupMessage
from ..agent.executor import AgentInvocation
from ..agent.submission import submit
from ..bootstrap import createExecutor
from ..config import Config
from ..harness.exec.environment import EnvironmentUnavailable
from ..logging import RunLog


def main(argv: Sequence[str] | None = None) -> int:
    parser = ArgumentParser(prog="openlibr", description="OpenLibr configuration and harness access; knowledge workflows are not implemented yet.")
    parser.add_argument("--config", type=Path, help="OpenLibr JSON configuration")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("config", help="Initialize configuration and print its location")
    commands.add_parser("harnesses", help="List registered products and their native options")
    submission = commands.add_parser("submit", help="Submit to the current invocation's validation channel")
    payload = submission.add_mutually_exclusive_group()
    payload.add_argument("--json", dest="json_payload")
    payload.add_argument("--file", type=Path)
    chat = commands.add_parser("chat", help="Execute through the generic harness contract")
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
        if args.command == "submit":
            text = args.json_payload if args.json_payload is not None else (
                args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
            )
            receipt = submit(dict(os.environ), json.loads(text))
            print(json.dumps(receipt.toDict(), ensure_ascii=False))
            return 0
        config = Config.load(args.config)
        if args.command == "config":
            print(json.dumps({"configFile": str(config.configFile), "configDirectory": str(config.configDirectory)}, ensure_ascii=False, indent=2))
            return 0
        if args.command == "harnesses":
            from ..harness.entry import registry
            print(json.dumps([{
                "name": descriptor.name, "description": descriptor.description,
                "options": [{"name": option.name, "kind": option.kind, "nullable": option.nullable,
                             "choices": option.choices, "description": option.description} for option in descriptor.options],
            } for descriptor in registry.descriptors()], ensure_ascii=False, indent=2))
            return 0
        if args.command == "chat":
            with RunLog.open(config, "chat") as run:
                return _chat(args, config, run)
        parser.print_help()
        print(f"\nConfiguration: {config.configFile}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, NotImplementedError, EnvironmentUnavailable) as error:
        print(f"openlibr: {error}", file=sys.stderr)
        return 1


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
    print(json.dumps({
        "status": result.status, "sessionID": result.sessionID,
        "artifacts": {key: str(value) for key, value in result.artifacts.items()},
        "text": result.text, "error": result.error,
        "stderr": result.stderr,
        "submitted": result.submitted, "complete": result.complete,
        "submission": result.submission.toDict() if result.submission is not None else None,
    }, ensure_ascii=False, indent=2))
    run.finish(outcome, reason=reason)
    return 0 if result.complete else 1
