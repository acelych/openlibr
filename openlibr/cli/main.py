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
from ..pipeline import createExecutor
from ..config import Config
from ..logging import RunLog
from ..prompts import PromptError, callerGuidance, chatSubmission
from ..workflows.controller import SubmissionResult, WorkflowError, WorkflowTask
from ..workflows.ingest import addRequest, mergeRequest
from ..workflows.retrieve import askRequest
from ..workflows.runner import WorkflowResult
from .knowledge import WorkflowClient, WorkflowClientError, runQuery
from .submit import submit
from .workflows import WorkflowInvocation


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


class TerminalSerializationError(Exception):
    """Terminal rendering failed; the CLI owns the user-facing problem text."""

    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


class _Parser(ArgumentParser):
    """ArgumentParser that never writes to a stream by itself.

    A command parser may own a lazy epilog source. It is read only when that
    exact parser formats help, so unrelated or top-level help stays free of
    caller resources.
    """

    def __init__(
        self, *args, command: str | None = None, epilogSource=None, **kwargs,
    ) -> None:
        self._command = command
        self._epilogSource = epilogSource
        super().__init__(*args, **kwargs)

    @staticmethod
    def _safeMessage(message: str) -> str:
        if message.startswith("unrecognized arguments:"):
            return "未知参数（未显示参数值）"
        if "invalid choice:" in message:
            return "无效的命令或参数"
        if message.startswith("argument ") and " value:" in message:
            return message.split(" value:", 1)[0] + " 的值无效（未显示参数值）"
        return message

    def format_help(self):
        # Python 3.14 adds argparse colors; keep help plain in every destination.
        if hasattr(self, "color"):
            self.color = False
        text = super().format_help()
        source = self._epilogSource
        if source is not None:
            text += "\n" + source() + "\n"
        return text

    def print_help(self, file=None):
        raise _HelpRequested(self.format_help())

    def exit(self, status=0, message=None):
        if status == 0:
            raise _HelpRequested(self.format_help())
        raise _UsageError(message or "invalid arguments", self._command)

    def error(self, message):
        raise _UsageError(self._safeMessage(message), self._command)


_ALL_TAGS = object()

_COMMANDS = frozenset({
    "config", "submit", "add", "ask", "task", "seek", "hist", "trace", "chat",
})

_QUERY_COMMANDS = frozenset({"seek", "hist", "trace"})


class CliParser:
    """The argparse tree, material validation, globals and query-chain syntax."""

    def __init__(self) -> None:
        self._parser: _Parser | None = None

    def parse(self, argv: Sequence[str]) -> Namespace:
        return self._buildParser().parse_args(list(argv))

    def formatHelp(self) -> str:
        return self._buildParser().format_help()

    def splitGlobals(self, argv: list[str]) -> tuple[str | None, list[str]]:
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

    def inferCommand(self, argv: Sequence[str]) -> str | None:
        try:
            _config, remaining = self.splitGlobals(list(argv))
        except _UsageError:
            return "openlibr"
        if not remaining:
            return None
        return remaining[0] if remaining[0] in _COMMANDS else None

    def validateChainedHelp(self, argv: list[str]) -> None:
        _config, remaining = self.splitGlobals(argv)
        if "@" not in remaining:
            return
        if not any(token in {"-h", "--help"} for token in remaining):
            return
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

    def queryErrorLocation(
        self, argv: Sequence[str],
    ) -> tuple[int | None, str | None]:
        _config, remaining = self.splitGlobals(list(argv))
        command = self.inferCommand(argv)
        if remaining and remaining[0] in _QUERY_COMMANDS:
            stage = remaining.count("@") + 1
            start = 0
            for index, token in enumerate(remaining):
                if token == "@":
                    start = index + 1
            return stage, remaining[start]
        return None, command

    def parseQueryChain(self, argv: list[str]) -> list[dict]:
        self.validateChainedHelp(argv)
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
        for index, segment in enumerate(segments, start=1):
            if not segment:
                raise _CliError("空查询段", stage=index, command="query")
            command = segment[0]
            if command not in _QUERY_COMMANDS:
                raise _CliError(
                    "查询段必须以 seek、hist 或 trace 开始",
                    stage=index, command="query",
                )
            try:
                args = self._queryParser(command).parse_args(segment[1:])
                step = self._stepFromArgs(command, args)
                kind = self._stepKind(step)
            except _UsageError as error:
                raise _CliError(
                    error.problem, stage=index, command=error.command or command,
                ) from error
            steps.append(step)
            kinds.append(kind)

        self._validateChain(steps, kinds)
        return steps

    def _buildParser(self) -> _Parser:
        if self._parser is not None:
            return self._parser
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
            commands.add_parser(
                name, help=description, description=description,
                allow_abbrev=False, command=name,
            )

        submission = commands.choices["submit"]
        payload = submission.add_mutually_exclusive_group()
        payload.add_argument("--json", dest="json_payload")
        payload.add_argument("--file", type=Path)

        add = commands.choices["add"]
        add._epilogSource = lambda: callerGuidance("add").strip()
        add.formatter_class = RawDescriptionHelpFormatter
        add.add_argument("text", nargs="?", help="Text material to ingest")
        self._addMaterialArguments(add)
        add.add_argument("--merge", nargs="+", metavar="EXP-ID", help="Organize existing factual experiences instead of ingesting text")

        ask = commands.choices["ask"]
        ask._epilogSource = lambda: callerGuidance("ask").strip()
        ask.formatter_class = RawDescriptionHelpFormatter
        ask.add_argument("question")
        self._addMaterialArguments(ask)

        task = commands.choices["task"]
        taskAction = task.add_mutually_exclusive_group(required=True)
        taskAction.add_argument("--get", action="store_true")
        taskAction.add_argument("--set", metavar="JSON")

        self._addSeekArguments(commands.choices["seek"])
        self._addHistArguments(commands.choices["hist"])
        self._addTraceArguments(commands.choices["trace"])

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
        self._parser = parser
        return parser

    def _validateMaterial(self, value: str) -> Path:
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

    def _addMaterialArguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "materials", nargs="*", type=self._validateMaterial, metavar="PATH",
            help="Read-only material files or directories (existing absolute paths)",
        )

    def _addSeekArguments(self, parser: ArgumentParser) -> None:
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument(
            "--tag", nargs="?", const=_ALL_TAGS, default=None, metavar="TAG",
            help="List all tags, or render TAG and its associated experiences",
        )
        action.add_argument("--exp", metavar="EXP-ID", help="Render one experience")

    def _addHistArguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "n", nargs="?", default="1", metavar="N",
            help="Maximum number of relevant commits (positive integer, default 1)",
        )

    def _addTraceArguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("hash", metavar="HASH", help="Commit hash without #")

    def _queryParser(self, command: str) -> _Parser:
        parser = _Parser(
            prog=f"openlibr {command}", allow_abbrev=False, command=command,
        )
        if command == "seek":
            self._addSeekArguments(parser)
        elif command == "hist":
            self._addHistArguments(parser)
        else:
            self._addTraceArguments(parser)
        return parser

    def _stepFromArgs(self, command: str, args: Namespace) -> dict:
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

    def _stepKind(self, step: dict) -> str:
        if step["command"] == "trace":
            return "version"
        if step["command"] == "hist":
            return "history"
        return {"tags": "tags", "tag": "tag", "exp": "experience"}[step["mode"]]

    def _validateChain(self, steps: list[dict], kinds: list[str]) -> None:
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


class CliApplication:
    """One CLI invocation: argv, environment snapshot, dispatch and exit translation."""

    def __init__(
        self, argv: Sequence[str] | None = None,
        environment: dict[str, str] | None = None, *,
        parser: CliParser | None = None,
        outlet=None,
        clientFactory=None,
        executorFactory=None,
        workflowFactory=None,
        queryRunner=None,
    ) -> None:
        self.argv = list(sys.argv[1:] if argv is None else argv)
        self.environment = dict(os.environ if environment is None else environment)
        self.parser = parser if parser is not None else CliParser()
        self.outlet = outlet if outlet is not None else TerminalOutlet()
        self.clientFactory = clientFactory if clientFactory is not None else WorkflowClient
        self.executorFactory = executorFactory if executorFactory is not None else createExecutor
        self.workflowFactory = workflowFactory if workflowFactory is not None else WorkflowInvocation
        self.queryRunner = queryRunner if queryRunner is not None else runQuery

    def run(self) -> int:
        try:
            output = self.dispatch()
            self.outlet.write(output)
            return 0
        except _HelpRequested as helpText:
            self.outlet.write(helpText.text)
            return 0
        except (
            _CliError, WorkflowClientError, _UsageError, TerminalSerializationError,
            OSError, ValueError, KeyError, TypeError, NotImplementedError,
            EnvironmentUnavailable, WorkflowError, PromptError,
        ) as error:
            self.outlet.writeError(self._translateError(error))
            return 1

    def _translateError(self, error: Exception) -> _CliError:
        if isinstance(error, _CliError):
            return error
        if isinstance(error, WorkflowClientError):
            command = error.command or error.operation or self.parser.inferCommand(self.argv)
            if (
                error.stage is None
                and error.operation not in (None, "request", "query")
            ):
                command = error.operation
            return _CliError(str(error), stage=error.stage, command=command)
        if isinstance(error, _UsageError):
            return _CliError(
                error.problem,
                command=error.command or self.parser.inferCommand(self.argv),
            )
        if isinstance(error, TerminalSerializationError):
            stage, command = self.parser.queryErrorLocation(self.argv)
            return _CliError(error.problem, stage=stage, command=command)
        return _CliError(str(error), command=self.parser.inferCommand(self.argv))

    def dispatch(self) -> object:
        raw = self.argv
        self.parser.validateChainedHelp(raw)
        _config, remaining = self.parser.splitGlobals(raw)
        if remaining and remaining[0] in _QUERY_COMMANDS:
            chain = self.parser.parseQueryChain(remaining)
            try:
                return self.queryRunner(self.environment, chain)
            except WorkflowClientError as error:
                if error.command in (None, "workflow", "query"):
                    error.command = chain[0]["command"]
                raise

        args = self.parser.parse(raw)
        try:
            if args.command == "task":
                return self._taskCommand(args)
            if args.command == "submit":
                text = args.json_payload if args.json_payload is not None else (
                    args.file.read_text(encoding="utf-8") if args.file else sys.stdin.read()
                )
                return submit(self.environment, json.loads(text))
            config = Config.load(args.config)
            if args.command is None:
                banner = self._versionBanner() if not raw else ""
                return f"{banner}{self.parser.formatHelp()}\nConfiguration: {config.configFile}\n"
            if args.command == "config":
                return config
            if args.command == "chat":
                with RunLog.open(config, "chat") as run:
                    output = self._chat(args, config, run)
                if isinstance(output, _CliError):
                    raise output
                return output
            if args.command == "add":
                return self._add(args, config)
            if args.command == "ask":
                return self._ask(args, config)
        except _CliError:
            raise
        except (OSError, ValueError, KeyError, TypeError, NotImplementedError, EnvironmentUnavailable, WorkflowError) as error:
            raise _CliError(str(error), command=args.command) from error

    def _versionLabel(self) -> str:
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

    def _versionBanner(self) -> str:
        from pyfiglet import figlet_format

        return (
            f"{figlet_format('OpenLibr', font='small').rstrip()}\n\n"
            f"{self._versionLabel()} | Facts first. Knowledge that evolves.\n\n"
        )

    def _taskCommand(self, args: Namespace):
        client = self.clientFactory(self.environment)
        if args.get:
            try:
                return client.taskGet()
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
            return client.taskSet(payload)
        except WorkflowClientError as error:
            if error.command in (None, "workflow"):
                error.command = "task"
            raise

    def _add(self, args: Namespace, config: Config) -> WorkflowResult:
        if bool(args.text) == bool(args.merge):
            raise ValueError("add requires either text or --merge EXP-ID...")
        operation = "merge" if args.merge else "add"
        if operation == "merge" and args.materials:
            raise ValueError("merge does not accept material paths")
        request = mergeRequest(args.merge) if operation == "merge" else addRequest(args.text, args.materials)
        invocation = self.workflowFactory(config, request).prepare()
        failure: _CliError | None = None
        with RunLog.open(
            config, operation, checkpointKey=invocation.requestKey,
        ) as run:
            result = invocation.bind(run).runAdd()
            outcome = self._workflowOutcome(result.status)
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

    def _ask(self, args: Namespace, config: Config) -> WorkflowResult:
        request = askRequest(args.question, args.materials)
        invocation = self.workflowFactory(config, request).prepare()
        failure: _CliError | None = None
        with RunLog.open(config, "ask") as run:
            result = invocation.bind(run).runAsk()
            if result.status == "succeeded" and result.answer is not None:
                run.finish("succeeded")
                return result
            outcome = (
                "incomplete"
                if result.status == "succeeded"
                else self._workflowOutcome(result.status)
            )
            run.finish(outcome, reason={"code": f"workflow_{outcome}"})
            failure = _CliError(
                result.reason or f"ask {outcome}: no answer submitted", command="ask",
            )
        assert failure is not None
        raise failure

    @staticmethod
    def _workflowOutcome(status: str) -> str:
        if status in {"succeeded", "incomplete", "failed", "cancelled"}:
            return status
        return "failed" if status == "unsupported" else "incomplete"

    def _chat(self, args: Namespace, config: Config, run: RunLog) -> AgentResult | _CliError:
        return ChatInvocation(
            args, config, run, executorFactory=self.executorFactory,
        ).run()


def main(argv: Sequence[str] | None = None) -> int:
    return CliApplication(argv).run()


class TerminalOutlet:
    """The only writer of stdout/stderr and YAML rendering."""

    class _Dumper(yaml.SafeDumper):
        """Readable YAML without normalizing unusual Unicode line separators."""

        def represent_str(self, value):
            style = '"' if any(char in value for char in "\x85\u2028\u2029") else (
                "|" if "\n" in value else None
            )
            return self.represent_scalar("tag:yaml.org,2002:str", value, style=style)

    _Dumper.add_representer(str, _Dumper.represent_str)

    def write(self, value) -> None:
        sys.stdout.write(self._render(value))

    def writeError(self, error: _CliError) -> None:
        stage = error.stage if error.stage is not None else (1 if error.command else None)
        if stage is not None:
            location = f"第 {stage} 段"
            if error.command:
                location += f" {error.command}"
            message = f"openlibr: {location}: {error.problem}"
        else:
            message = f"openlibr: {error.problem}"
        print(message, file=sys.stderr)

    def _project(self, value):
        if isinstance(value, Config):
            return {
                "configFile": str(value.configFile),
                "configDirectory": str(value.configDirectory),
            }
        if isinstance(value, WorkflowTask):
            return self._taskDocument(value)
        if isinstance(value, SubmissionResult):
            return self._submissionDocument(value)
        if isinstance(value, WorkflowResult):
            return self._workflowDocument(value)
        if isinstance(value, AgentResult):
            return self._agentDocument(value)
        if isinstance(value, SubmissionReceipt):
            return value.toDict()
        return value

    def _render(self, value) -> str:
        if isinstance(value, str):
            return value if value.endswith("\n") else value + "\n"
        try:
            return yaml.dump(
                self._project(value), Dumper=self._Dumper, allow_unicode=True,
                sort_keys=False, default_flow_style=False, indent=2,
            )
        except yaml.YAMLError as error:
            raise TerminalSerializationError(
                "无法将命令结果序列化为 YAML",
            ) from error

    def _taskDocument(self, task: WorkflowTask) -> dict:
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

    def _submissionDocument(self, result: SubmissionResult) -> dict:
        document: dict = {}
        if result.text:
            document["回执"] = result.text
        if result.stateComplete:
            document["状态"] = "当前状态工作完成。"
        if result.finished:
            document["状态"] = "任务完成。"
        if result.nextTask is not None:
            document["下一任务"] = self._taskDocument(result.nextTask)
        return document

    def _workflowDocument(self, result: WorkflowResult) -> dict:
        if result.answer is not None:
            return result.answer
        return {
            "status": result.status,
            "activity": result.activity,
            "action": result.action,
            "counts": result.counts,
            "reason": result.reason,
        }

    def _agentDocument(self, result: AgentResult) -> dict:
        return {
            "status": result.status, "sessionID": result.sessionID,
            "artifacts": {key: str(value) for key, value in result.artifacts.items()},
            "text": result.text, "error": result.error,
            "stderr": result.stderr,
            "submitted": result.submitted, "complete": result.complete,
            "submission": result.submission.toDict() if result.submission is not None else None,
        }


class ChatInvocation:
    """One generic chat call: configuration, context, execution and settlement."""

    def __init__(
        self, args: Namespace, config: Config, run: RunLog,
        executorFactory=None,
    ) -> None:
        self.args = args
        self.config = config
        self.log = run
        self.executorFactory = executorFactory if executorFactory is not None else createExecutor
        self.executor = None

    def run(self) -> AgentResult | _CliError:
        self.log.publish(
            "running", activity="chat", action="assembling", trigger="request_received",
        )
        invocation = self._prepare()
        self.log.publish(
            "running", activity="chat", action="executing",
            current={"invocationId": invocation.id}, trigger="invocation_prepared",
        )
        self.log.logger(__name__, invocationId=invocation.id).info(
            "Starting agent invocation", extra={"event": "invocation_started"})
        result = self.executor.run(invocation)
        self.log.publish("running", activity="chat", action="result_received", current={
            "invocationId": result.invocationId, "runtimeStatus": result.status,
            "submitted": result.submitted, "complete": result.complete,
        }, trigger="invocation_finished")
        return self._settle(result)

    def _prepare(self) -> AgentInvocation:
        overrides = {}
        for item in self.args.harness_option:
            key, separator, value = item.partition("=")
            if not separator or not key:
                raise ValueError("Expected --harness-option NAME=JSON")
            try:
                overrides[key] = json.loads(value)
            except json.JSONDecodeError:
                overrides[key] = value
        environmentPolicy = None
        if self.args.require_submission:
            from dataclasses import replace
            from ..pipeline import clientReadOnlyPaths, environmentPolicyFromConfig

            basePolicy = environmentPolicyFromConfig(self.config)
            environmentPolicy = replace(
                basePolicy,
                readOnlyPaths=(*basePolicy.readOnlyPaths, *clientReadOnlyPaths()),
            )
        self.executor = self.executorFactory(
            self.config, self.args.harness, projectDirectory=self.args.work_dir,
            overrides=overrides, environmentPolicy=environmentPolicy,
        )
        path = self.args.always_on_file
        if self.args.always_on is not None:
            text = self.args.always_on
        else:
            path = path if path is not None else self.config.getPath("alwaysOn")
            text = path.read_text(encoding="utf-8") if path else ""
        message = self.args.message
        if self.args.require_submission:
            message += "\n" + chatSubmission(shlex.join([
                sys.executable, "-m", "openlibr", "submit",
                "--json", '{"result":"your result"}',
            ]))
        plan = ContextPlan(
            uuid4().hex, "ready",
            AlwaysOnContext([ContextBlock(
                str(path or "argument"),
                hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "text", "full", text,
            )] if text else []),
            StartupMessage(message), ContextManifest([], [], []),
        )
        # Make the same source-tree CLI available to a child in another workdir.
        # Installed deployments work without this; no native-product names appear.
        environment = {}
        if self.args.require_submission:
            from ..pipeline import clientPythonPath

            environment["PYTHONPATH"] = clientPythonPath()
        return AgentInvocation(
            plan.id, contextPlan=plan, sessionID=self.args.session,
            requireSubmission=self.args.require_submission,
            environment=environment,
        )

    def _settle(self, result: AgentResult) -> AgentResult | _CliError:
        if result.complete:
            outcome, reason = "succeeded", None
        elif result.status == "succeeded":
            outcome, reason = "incomplete", {"code": "submission_missing"}
        elif result.status == "cancelled":
            outcome, reason = "cancelled", {"code": "cancelled"}
        else:
            outcome, reason = "failed", {"code": result.status}
        self.log.finish(outcome, reason=reason)
        if not result.complete:
            return _CliError(
                f"chat {outcome}: {result.error or result.status}", command="chat",
            )
        return result
