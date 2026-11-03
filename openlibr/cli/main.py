"""Configuration, generic harness calls, workflow entry points and CLI clients."""

from argparse import ArgumentParser, ArgumentTypeError, Namespace, RawDescriptionHelpFormatter
from collections.abc import Sequence
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from uuid import uuid4

import yaml

from openlibr.agent import (
    AgentInvocation, AgentResult, AlwaysOnContext, ContextBlock, ContextManifest,
    ContextPlan, EnvironmentUnavailable, StartupMessage, SubmissionReceipt,
)
from ..pipeline import createExecutor, validateWorkflowResources
from ..config import Config
from ..logging import RunLog
from ..prompts import PromptError, callerGuidance, chatSubmission
from ..workflows.controller import (
    SubmissionResult, WorkflowError, WorkflowRequest, WorkflowTask, requestKey,
)
from ..workflows.ingest import addRequest, mergeRequest
from ..workflows.retrieve import askRequest
from ..workflows.runner import WorkflowResult
from .knowledge import WorkflowClientError, runQuery, taskGet, taskSet
from .submit import submit
from .workflows import runAdd, runAsk


class _HelpRequested(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class _UsageError(Exception):
    def __init__(self, problem: str, command: str | None = None) -> None:
        super().__init__(problem)
        self.problem = problem
        self.command = command


class _CliError(Exception):
    def __init__(
        self, problem: str, *, stage: int | None = None, command: str | None = None,
    ) -> None:
        super().__init__(problem)
        self.problem = problem
        self.stage = stage
        self.command = command


class _Parser(ArgumentParser):
    """ArgumentParser that never writes to a stream by itself."""

    _command: str | None = None

    def format_help(self):
        # Python 3.14 adds argparse colors; keep help plain in every destination.
        if hasattr(self, "color"):
            self.color = False
        text = super().format_help()
        if self._command in {"add", "ask"}:
            text += "\n" + callerGuidance(self._command).strip() + "\n"
        return text

    def print_help(self, file=None):
        raise _HelpRequested(self.format_help())

    def exit(self, status=0, message=None):
        if status == 0:
            raise _HelpRequested(self.format_help())
        raise _UsageError(message or "invalid arguments", self._command)

    def error(self, message):
        raise _UsageError(_safeParserMessage(message), self._command)


def _safeParserMessage(message: str) -> str:
    if message.startswith("unrecognized arguments:"):
        return "未知参数（未显示参数值）"
    if "invalid choice:" in message:
        return "无效的命令或参数"
    if message.startswith("argument ") and " value:" in message:
        return message.split(" value:", 1)[0] + " 的值无效（未显示参数值）"
    return message


_ALL_TAGS = object()


def _addSeekArguments(parser: ArgumentParser) -> None:
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--tag", nargs="?", const=_ALL_TAGS, default=None, metavar="TAG",
        help="List all tags, or render TAG and its associated experiences",
    )
    action.add_argument("--exp", metavar="EXP-ID", help="Render one experience")


def _addHistArguments(parser: ArgumentParser) -> None:
    parser.add_argument(
        "n", nargs="?", default="1", metavar="N",
        help="Maximum number of relevant commits (positive integer, default 1)",
    )


def _addTraceArguments(parser: ArgumentParser) -> None:
    parser.add_argument("hash", metavar="HASH", help="Commit hash without #")


def _materialPath(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ArgumentTypeError(f"Material path must be absolute: {value}")
    if path.is_symlink():
        raise ArgumentTypeError(f"Material path must not be a symbolic link: {value}")
    if not path.exists():
        raise ArgumentTypeError(f"Material path does not exist: {value}")
    if not (path.is_file() or path.is_dir()):
        raise ArgumentTypeError(f"Material path must be a regular file or directory: {value}")
    return path


def _addMaterialArguments(parser: ArgumentParser) -> None:
    parser.add_argument(
        "materials", nargs="*", type=_materialPath, metavar="PATH",
        help="Read-only material files or directories (existing absolute paths)",
    )


def _buildParser() -> _Parser:
    parser = _Parser(
        prog="openlibr",
        description="OpenLibr — fact-first experience library.",
        epilog=(
            "Examples:\n"
            '  openlibr add "An observation, its conditions and outcome"\n'
            '  openlibr ask "What do we know about this problem?"\n'
            "  openlibr config\n"
            "\nUse 'openlibr COMMAND --help' for command details."
        ),
        formatter_class=RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument("--config", type=Path, help="OpenLibr JSON configuration")
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", parser_class=_Parser,
    )

    for name, description in (
        ("config", "Initialize configuration and print its location"),
        ("submit", "Submit to the current invocation's validation channel"),
        ("add", "Ingest text and referenced files or directories, or organize existing facts"),
        ("ask", "Find knowledge for a question"),
        ("task", "Read or submit the current Agent task"),
        ("seek", "Read-only knowledge queries for the current Agent stage"),
        ("hist", "Show relevant commit history"),
        ("trace", "Select a commit's knowledge view for a following query"),
        ("chat", "Execute through the generic harness contract"),
    ):
        command = commands.add_parser(
            name, help=description, description=description, allow_abbrev=False,
        )
        command._command = name

    submission = commands.choices["submit"]
    payload = submission.add_mutually_exclusive_group()
    payload.add_argument("--json", dest="json_payload")
    payload.add_argument("--file", type=Path)

    add = commands.choices["add"]
    add.add_argument("text", nargs="?", help="Text material to ingest")
    _addMaterialArguments(add)
    add.add_argument("--merge", nargs="+", metavar="EXP-ID", help="Organize existing factual experiences instead of ingesting text")

    ask = commands.choices["ask"]
    ask.add_argument("question")
    _addMaterialArguments(ask)

    task = commands.choices["task"]
    taskAction = task.add_mutually_exclusive_group(required=True)
    taskAction.add_argument("--get", action="store_true")
    taskAction.add_argument("--set", metavar="JSON")

    _addSeekArguments(commands.choices["seek"])
    _addHistArguments(commands.choices["hist"])
    _addTraceArguments(commands.choices["trace"])

    chat = commands.choices["chat"]
    chat.add_argument("--harness")
    context = chat.add_mutually_exclusive_group()
    context.add_argument("--always-on")
    context.add_argument("--always-on-file", type=Path)
    chat.add_argument("--message", required=True)
    chat.add_argument("--session")
    chat.add_argument("--work-dir", type=Path)
    chat.add_argument("--harness-option", action="append", default=[], metavar="NAME=JSON", help="Product-specific override, validated by its descriptor")
    chat.add_argument("--require-submission", action="store_true")
    return parser


def _queryParser(command: str) -> _Parser:
    parser = _Parser(prog=f"openlibr {command}", allow_abbrev=False)
    parser._command = command
    if command == "seek":
        _addSeekArguments(parser)
    elif command == "hist":
        _addHistArguments(parser)
    else:
        _addTraceArguments(parser)
    return parser


def _splitLeadingGlobals(argv: list[str]) -> tuple[str | None, list[str]]:
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--config":
            if index + 1 >= len(argv):
                raise _UsageError("--config 需要配置路径", "openlibr")
            index += 2
            continue
        if token.startswith("--config="):
            if token == "--config=":
                raise _UsageError("--config 需要配置路径", "openlibr")
            index += 1
            continue
        break
    return None, argv[index:]


def _parseQueryChain(argv: list[str]) -> list[dict]:
    segments: list[list[str]] = []
    current: list[str] = []
    for token in argv:
        if token == "@":
            segments.append(current)
            current = []
        else:
            current.append(token)
    segments.append(current)

    steps: list[dict] = []
    kinds: list[str] = []
    multiple = len(segments) > 1
    for index, segment in enumerate(segments, start=1):
        if not segment:
            raise _CliError("空查询段", stage=index, command="query")
        command = segment[0]
        if multiple and any(token in {"-h", "--help"} for token in segment):
            raise _CliError(
                "帮助只能用于独立单条查询命令",
                stage=index,
                command=command if command in {"seek", "hist", "trace"} else "query",
            )
        if command not in {"seek", "hist", "trace"}:
            raise _CliError(
                "查询段必须以 seek、hist 或 trace 开始",
                stage=index, command="query",
            )
        try:
            args = _queryParser(command).parse_args(segment[1:])
            step = _stepFromArgs(command, args)
            kind = _stepKind(step)
        except _UsageError as error:
            raise _CliError(
                error.problem, stage=index, command=error.command or command,
            ) from error
        steps.append(step)
        kinds.append(kind)

    _validateChain(steps, kinds)
    return steps


def _stepFromArgs(command: str, args: Namespace) -> dict:
    if command == "seek":
        if args.tag is _ALL_TAGS:
            return {"command": "seek", "mode": "tags"}
        if args.tag is not None:
            if not args.tag:
                raise _UsageError("Tag 名称必须非空", "seek")
            return {"command": "seek", "mode": "tag", "value": args.tag}
        if args.exp is not None:
            if not args.exp:
                raise _UsageError("经验 id 必须非空", "seek")
            return {"command": "seek", "mode": "exp", "value": args.exp}
        raise _UsageError("seek 需要 --tag 或 --exp", "seek")
    if command == "hist":
        try:
            limit = int(args.n)
        except (TypeError, ValueError):
            raise _UsageError("hist 的 N 必须是正整数", "hist") from None
        if limit < 1:
            raise _UsageError("hist 的 N 必须是正整数", "hist")
        return {"command": "hist", "limit": limit}
    value = args.hash
    if not isinstance(value, str) or not value:
        raise _UsageError("trace 需要提交哈希", "trace")
    if "#" in value:
        raise _UsageError("trace 提交哈希不带 #", "trace")
    return {"command": "trace", "hash": value}


def _stepKind(step: dict) -> str:
    if step["command"] == "trace":
        return "version"
    if step["command"] == "hist":
        return "history"
    return {"tags": "tags", "tag": "tag", "exp": "experience"}[step["mode"]]


def _validateChain(steps: list[dict], kinds: list[str]) -> None:
    total = len(steps)
    for index, (step, kind) in enumerate(zip(steps, kinds), start=1):
        command = step["command"]
        previous = kinds[index - 2] if index > 1 else None
        if command == "trace":
            if index != 1:
                raise _CliError("trace 只能位于查询链首段", stage=index, command=command)
            if index == total:
                raise _CliError("trace 后必须接 seek 或 hist", stage=index, command=command)
        elif command == "seek":
            if previous not in (None, "version"):
                raise _CliError(
                    "seek 只能接在 trace 之后或作为首段", stage=index, command=command,
                )
            if kind == "tags" and index != total:
                raise _CliError(
                    "标签列表只能作为查询链末段", stage=index, command=command,
                )
        elif command == "hist":
            if previous not in (None, "tag", "experience", "version"):
                raise _CliError(
                    "hist 只能接在 seek 或 trace 之后或作为首段",
                    stage=index, command=command,
                )
            if index != total:
                raise _CliError("hist 只能作为查询链末段", stage=index, command=command)


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        output = _dispatch(raw)
        _writeTerminal(output)
        return 0
    except _HelpRequested as helpText:
        _writeTerminal(helpText.text)
        return 0
    except _CliError as error:
        _writeError(error)
        return 1
    except WorkflowClientError as error:
        command = error.command or error.operation or _inferCommand(raw)
        if (
            error.stage is None
            and error.operation not in (None, "request", "query")
        ):
            command = error.operation
        _writeError(_CliError(str(error), stage=error.stage, command=command))
        return 1
    except _UsageError as error:
        _writeError(_CliError(error.problem, command=error.command or _inferCommand(raw)))
        return 1
    except yaml.YAMLError:
        _config, remaining = _splitLeadingGlobals(raw)
        stage = None
        command = _inferCommand(raw)
        if remaining and remaining[0] in {"seek", "hist", "trace"}:
            stage = remaining.count("@") + 1
            start = 0
            for index, token in enumerate(remaining):
                if token == "@":
                    start = index + 1
            command = remaining[start]
        _writeError(_CliError(
            "无法将命令结果序列化为 YAML", stage=stage, command=command,
        ))
        return 1
    except (OSError, ValueError, KeyError, TypeError, NotImplementedError, EnvironmentUnavailable, WorkflowError, PromptError) as error:
        _writeError(_CliError(str(error), command=_inferCommand(raw)))
        return 1


def _dispatch(raw: list[str]) -> object:
    _config, remaining = _splitLeadingGlobals(raw)
    if "@" in remaining and any(token in {"-h", "--help"} for token in remaining):
        stage = 1
        command = remaining[0] if remaining else "openlibr"
        segmentStart = True
        for token in remaining:
            if token == "@":
                stage += 1
                segmentStart = True
            elif segmentStart:
                command = token
                segmentStart = False
            if token in {"-h", "--help"}:
                raise _CliError(
                    "帮助只能用于独立单条命令，不能与 @ 链式调用混用",
                    stage=stage, command=command,
                )
    if remaining and remaining[0] in {"seek", "hist", "trace"}:
        chain = _parseQueryChain(remaining)
        try:
            return runQuery(dict(os.environ), chain)
        except WorkflowClientError as error:
            if error.command in (None, "workflow", "query"):
                error.command = chain[0]["command"]
            raise

    parser = _buildParser()
    args = parser.parse_args(raw)
    try:
        if args.command == "task":
            return _taskCommand(args)
        if args.command == "submit":
            text = args.json_payload if args.json_payload is not None else (
                args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
            )
            return submit(dict(os.environ), json.loads(text))
        config = Config.load(args.config)
        if args.command is None:
            banner = _startupBanner() if not raw else ""
            return f"{banner}{parser.format_help()}\nConfiguration: {config.configFile}\n"
        if args.command == "config":
            return config
        if args.command == "chat":
            with RunLog.open(config, "chat") as run:
                output = _chat(args, config, run)
            if isinstance(output, _CliError):
                raise output
            return output
        if args.command == "add":
            return _add(args, config)
        if args.command == "ask":
            return _ask(args, config)
    except _CliError:
        raise
    except (OSError, ValueError, KeyError, TypeError, NotImplementedError, EnvironmentUnavailable, WorkflowError) as error:
        raise _CliError(str(error), command=args.command) from error


_COMMANDS = frozenset({
    "config", "submit", "add", "ask", "task", "seek", "hist", "trace", "chat",
})


def _versionLabel() -> str:
    root = Path(__file__).resolve().parents[2]
    if (root / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "-C", str(root), "describe", "--tags", "--match", "v[0-9]*", "--dirty"],
                capture_output=True, text=True, timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        else:
            return result.stdout.strip() if result.returncode == 0 else "unreleased"
    try:
        return f"v{version('openlibr')}"
    except PackageNotFoundError:
        return "unreleased"


def _startupBanner() -> str:
    from pyfiglet import figlet_format

    return (
        f"{figlet_format('OpenLibr', font='small').rstrip()}\n\n"
        f"{_versionLabel()} | Facts first. Knowledge that evolves.\n\n"
    )


def _inferCommand(raw: Sequence[str]) -> str | None:
    try:
        _config, remaining = _splitLeadingGlobals(list(raw))
    except _UsageError:
        return "openlibr"
    if not remaining:
        return None
    return remaining[0] if remaining[0] in _COMMANDS else None


def _terminalDocument(value):
    if isinstance(value, Config):
        return {
            "configFile": str(value.configFile),
            "configDirectory": str(value.configDirectory),
        }
    if isinstance(value, WorkflowTask):
        return _taskDocument(value)
    if isinstance(value, SubmissionResult):
        return _submissionDocument(value)
    if isinstance(value, WorkflowResult):
        return _workflowDocument(value)
    if isinstance(value, AgentResult):
        return _agentDocument(value)
    if isinstance(value, SubmissionReceipt):
        return value.toDict()
    return value


class _TerminalDumper(yaml.SafeDumper):
    """Readable YAML without normalizing unusual Unicode line separators."""

    def represent_str(self, value):
        style = '"' if any(char in value for char in "\x85\u2028\u2029") else (
            "|" if "\n" in value else None
        )
        return self.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_TerminalDumper.add_representer(str, _TerminalDumper.represent_str)


def _writeTerminal(value) -> None:
    if isinstance(value, str):
        text = value if value.endswith("\n") else value + "\n"
    else:
        text = yaml.dump(
            _terminalDocument(value), Dumper=_TerminalDumper, allow_unicode=True,
            sort_keys=False, default_flow_style=False, indent=2,
        )
    sys.stdout.write(text)


def _writeError(error: _CliError) -> None:
    stage = error.stage if error.stage is not None else (1 if error.command else None)
    if stage is not None:
        location = f"第 {stage} 段"
        if error.command:
            location += f" {error.command}"
        message = f"openlibr: {location}: {error.problem}"
    else:
        message = f"openlibr: {error.problem}"
    print(message, file=sys.stderr)


def _taskDocument(task: WorkflowTask) -> dict:
    document: dict = {
        "任务": {
            "activity": task.activity,
            "action": task.action,
            "item": task.itemId,
        },
        "说明": task.instruction,
    }
    if task.details:
        document["范围"] = list(task.details)
    if task.example is not None:
        document["提交格式（task --set 使用 JSON）"] = json.dumps(
            task.example, ensure_ascii=False, indent=2,
        )
    return document


def _submissionDocument(result: SubmissionResult) -> dict:
    document: dict = {}
    if result.text:
        document["回执"] = result.text
    if result.stateComplete:
        document["状态"] = "当前状态工作完成。"
    if result.finished:
        document["状态"] = "任务完成。"
    if result.nextTask is not None:
        document["下一任务"] = _taskDocument(result.nextTask)
    return document


def _workflowDocument(result: WorkflowResult) -> dict:
    if result.answer is not None:
        return result.answer
    return {
        "status": result.status,
        "activity": result.activity,
        "action": result.action,
        "counts": result.counts,
        "reason": result.reason,
    }


def _agentDocument(result: AgentResult) -> dict:
    return {
        "status": result.status, "sessionID": result.sessionID,
        "artifacts": {key: str(value) for key, value in result.artifacts.items()},
        "text": result.text, "error": result.error,
        "stderr": result.stderr,
        "submitted": result.submitted, "complete": result.complete,
        "submission": result.submission.toDict() if result.submission is not None else None,
    }


def _taskCommand(args: Namespace):
    environment = dict(os.environ)
    if args.get:
        try:
            return taskGet(environment)
        except WorkflowClientError as error:
            if error.command in (None, "workflow"):
                error.command = "task"
            raise
    try:
        payload = json.loads(args.set)
    except ValueError as error:
        raise _CliError(
            f"Invalid JSON for task --set: {error}", command="task --set",
        ) from error
    try:
        return taskSet(environment, payload)
    except WorkflowClientError as error:
        if error.command in (None, "workflow"):
            error.command = "task"
        raise


def _add(args: Namespace, config: Config) -> WorkflowResult:
    if bool(args.text) == bool(args.merge):
        raise ValueError("add requires either text or --merge EXP-ID...")
    operation = "merge" if args.merge else "add"
    if operation == "merge" and args.materials:
        raise ValueError("merge does not accept material paths")
    request = mergeRequest(args.merge) if operation == "merge" else addRequest(args.text, args.materials)
    key = _validateWorkflowRequest(config, request)
    failure: _CliError | None = None
    with RunLog.open(config, operation, checkpointKey=key) as run:
        result = runAdd(config, request, run)
        outcome = _workflowOutcome(result.status)
        run.finish(
            outcome,
            reason=None if outcome == "succeeded" else {"code": f"workflow_{outcome}"},
        )
        if outcome != "succeeded":
            failure = _CliError(
                result.reason or f"workflow {outcome}", command=operation,
            )
        else:
            return result
    assert failure is not None
    raise failure


def _ask(args: Namespace, config: Config) -> WorkflowResult:
    request = askRequest(args.question, args.materials)
    _validateWorkflowRequest(config, request)
    failure: _CliError | None = None
    with RunLog.open(config, "ask") as run:
        result = runAsk(config, request, run)
        if result.status == "succeeded" and result.answer is not None:
            run.finish("succeeded")
            return result
        outcome = _workflowOutcome(result.status)
        run.finish(outcome, reason={"code": f"workflow_{outcome}"})
        failure = _CliError(
            result.reason or f"ask {outcome}: no answer submitted", command="ask",
        )
    assert failure is not None
    raise failure


def _validateWorkflowRequest(config: Config, request: WorkflowRequest) -> str:
    validateWorkflowResources(
        config, (Path(path) for path in request.materials), config.getPath("library"),
    )
    return requestKey(request)


def _workflowOutcome(status: str) -> str:
    if status in {"succeeded", "incomplete", "failed", "cancelled"}:
        return status
    return "failed" if status == "unsupported" else "incomplete"


def _chat(args: Namespace, config: Config, run: RunLog) -> AgentResult | _CliError:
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
    environmentPolicy = None
    if args.require_submission:
        from dataclasses import replace
        from ..pipeline import clientReadOnlyPaths, environmentPolicyFromConfig

        basePolicy = environmentPolicyFromConfig(config)
        environmentPolicy = replace(
            basePolicy,
            readOnlyPaths=(*basePolicy.readOnlyPaths, *clientReadOnlyPaths()),
        )
    executor = createExecutor(
        config, args.harness, projectDirectory=args.work_dir,
        overrides=overrides, environmentPolicy=environmentPolicy,
    )
    path = args.always_on_file
    if args.always_on is not None:
        text = args.always_on
    else:
        path = path if path is not None else config.getPath("alwaysOn")
        text = path.read_text(encoding="utf-8") if path else ""
    message = args.message
    if args.require_submission:
        message += "\n" + chatSubmission(shlex.join([
            sys.executable, "-m", "openlibr", "submit", "--json", '{"result":"your result"}',
        ]))
    plan = ContextPlan(
        uuid4().hex, "ready",
        AlwaysOnContext([ContextBlock(
            str(path or "argument"), hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "text", "full", text,
        )] if text else []),
        StartupMessage(message), ContextManifest([], [], []),
    )
    # Make the same source-tree CLI available to a child in another workdir.
    # Installed deployments work without this; no native-product names appear.
    environment = {}
    if args.require_submission:
        from ..pipeline import clientPythonPath

        environment["PYTHONPATH"] = clientPythonPath()
    run.publish("running", activity="chat", action="executing",
                current={"invocationId": plan.id}, trigger="invocation_prepared")
    run.logger(__name__, invocationId=plan.id).info(
        "Starting agent invocation", extra={"event": "invocation_started"})
    result = executor.run(AgentInvocation(
        plan.id, contextPlan=plan, sessionID=args.session,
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
    run.finish(outcome, reason=reason)
    if not result.complete:
        return _CliError(
            f"chat {outcome}: {result.error or result.status}", command="chat",
        )
    return result
