"""The configured work subject and its result value."""

from collections.abc import Collection, Mapping
import json
import os
import re
import tempfile
from pathlib import Path
from threading import Event, Lock
from uuid import uuid4

from .harness.base import Harness
from .utils.configuration import AgentConfig, AgentConfigBuilder
from .utils.context import AgentContext


class AgentResult:
    """Read-only snapshot of one run; diagnostics stay in events and logs."""

    _statuses = frozenset({"succeeded", "failed", "cancelled", "unsupported"})

    def __init__(
        self,
        status: str,
        text: str = "",
        error: str | None = None,
        artifacts: Mapping[str, Path] | None = None,
    ) -> None:
        if status not in self._statuses:
            raise ValueError(f"Invalid agent result status: {status}")
        if not isinstance(text, str):
            raise TypeError("Agent result text must be a string")
        if error is not None and not isinstance(error, str):
            raise TypeError("Agent result error must be a string or None")
        if artifacts is not None and not isinstance(artifacts, Mapping):
            raise TypeError("Agent result artifacts must be a mapping")
        self._status = status
        self._text = text
        self._error = error
        self._artifacts = dict(artifacts or {})

    @property
    def status(self) -> str:
        return self._status

    @property
    def text(self) -> str:
        return self._text

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def artifacts(self) -> dict[str, Path]:
        return dict(self._artifacts)

    @property
    def complete(self) -> bool:
        return self._status == "succeeded"


class Agent:
    """A configured work subject; the active Harness performs each run."""

    _contextIdPattern = re.compile(r"[A-Za-z0-9._-]+")

    def __init__(self, builder: AgentConfigBuilder) -> None:
        if not isinstance(builder, AgentConfigBuilder):
            raise TypeError("Agent requires an AgentConfigBuilder")
        self._cfg = builder.build()
        self._runLock = Lock()
        self._running = False
        self._harness = Harness.resolve(self._cfg.activeHarness)(self._cfg)

    @property
    def cfg(self) -> AgentConfig:
        return self._cfg

    def newContext(self, base: Path | str | None = None) -> AgentContext:
        location = self._cfg.paths.workspace if base is None else base
        return AgentContext(uuid4().hex, location)

    def loadContext(self, id: str) -> AgentContext:
        path = self._contextPath(id)
        self._requireRegularFile(path, id)
        document = self._readDocument(path, id)
        context = AgentContext.fromDocument(document)
        if context.id != id:
            raise ValueError(f"Context id does not match its file: {id}")
        return context

    def saveContext(self, context: AgentContext) -> None:
        if not isinstance(context, AgentContext):
            raise TypeError("saveContext requires an AgentContext")
        identifier = self._validateContextId(context.id)
        directory = self._contextDirectory()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        path = directory / f"{identifier}.json"
        if os.path.lexists(path):
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Context target is not a regular file: {identifier}")
            existing = AgentContext.fromDocument(self._readDocument(path, identifier))
            if existing.revision != context.revision:
                raise ValueError(
                    f"Context revision conflict for {identifier}: "
                    f"stored {existing.revision}, current {context.revision}"
                )
        newRevision = context.revision + 1
        document = context.toDocument()
        document["revision"] = newRevision
        self._publish(path, directory, document)
        context.setRevision(newRevision)

    def listContexts(self) -> list[str]:
        directory = self._contextDirectory()
        if not directory.is_dir():
            return []
        identifiers = [
            entry.name[: -len(".json")]
            for entry in os.scandir(directory)
            if entry.name.endswith(".json")
            and entry.is_file(follow_symlinks=False)
        ]
        return sorted(identifiers)

    def run(
        self,
        context: AgentContext,
        message: str,
        *,
        invocationId: str | None = None,
        requiredCapabilities: Collection[str] = (),
        environment: Mapping[str, str] | None = None,
        cancellation: Event | None = None,
        onEvent=None,
    ) -> AgentResult:
        if not isinstance(context, AgentContext):
            raise TypeError("Agent run requires an AgentContext")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("Agent run requires a nonempty message")
        if isinstance(requiredCapabilities, str):
            raise ValueError("requiredCapabilities must be a collection of names")
        try:
            capabilities = set(requiredCapabilities)
        except TypeError as error:
            raise TypeError(
                "requiredCapabilities must be a collection of names"
            ) from error
        if any(not isinstance(name, str) or not name for name in capabilities):
            raise ValueError("requiredCapabilities must contain nonempty strings")
        if environment is None:
            variables: dict[str, str] = {}
        elif not isinstance(environment, Mapping):
            raise TypeError("environment must be a mapping or None")
        else:
            variables = dict(environment)
            if any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in variables.items()
            ):
                raise ValueError("environment must map strings to strings")
        if cancellation is not None and not isinstance(cancellation, Event):
            raise TypeError("cancellation must be a threading.Event")
        if onEvent is not None and not callable(onEvent):
            raise TypeError("onEvent must be callable")
        if invocationId is None:
            identifier = uuid4().hex
        elif not isinstance(invocationId, str) or not invocationId:
            raise ValueError("invocationId must be a nonempty string or None")
        else:
            identifier = invocationId

        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Agent does not support overlapping runs")
        self._running = True
        contextAcquired = False
        try:
            if not context._runLock.acquire(blocking=False):
                raise RuntimeError(
                    "Agent context is already in use by another run"
                )
            contextAcquired = True
            context.validate()
            self._harness.load(context)
            context.appendUser(message)
            self._harness.run(
                invocationId=identifier,
                cancellation=cancellation,
                environment=variables,
                requiredFeatures=capabilities,
                onEvent=onEvent,
            )
            return AgentResult(
                self._harness.status,
                self._harness.text,
                self._harness.error,
                self._harness.artifacts,
            )
        finally:
            if contextAcquired:
                context._runLock.release()
            self._running = False
            self._runLock.release()

    def tokenUsage(self, context: AgentContext, unit: str = "tokens"):
        return self._harness.tokenUsage(context, unit)

    def listModels(self):
        return self._harness.listModels()

    def useHarness(self, name: str) -> None:
        """Construct, verify and swap the active harness under the run lock."""
        if not isinstance(name, str) or not name:
            raise ValueError("Harness name must be a nonempty string")
        if not self._runLock.acquire(blocking=False):
            raise RuntimeError("Cannot switch harness while the agent is running")
        self._running = True
        try:
            if name == self._cfg.activeHarness:
                return
            if name not in self._cfg.harnesses:
                raise ValueError(f"Harness group {name!r} is not configured")
            if self._harness._running:
                raise RuntimeError(
                    "Cannot switch harness while the agent is running"
                )
            newCfg = self._cfg.withActiveHarness(name)
            candidate = Harness.resolve(name)(newCfg)
            previous = self._harness
            previous.eject()
            self._harness = candidate
            self._cfg = newCfg
        finally:
            self._running = False
            self._runLock.release()

    def _contextDirectory(self) -> Path:
        return self._cfg.paths.adapter / "contexts"

    def _validateContextId(self, identifier: str) -> str:
        if (
            not isinstance(identifier, str)
            or not identifier
            or identifier in {".", ".."}
            or self._contextIdPattern.fullmatch(identifier) is None
        ):
            raise ValueError(f"Invalid context id: {identifier!r}")
        return identifier

    def _contextPath(self, identifier: str) -> Path:
        return self._contextDirectory() / f"{self._validateContextId(identifier)}.json"

    def _requireRegularFile(self, path: Path, identifier: str) -> None:
        if path.is_symlink():
            raise ValueError(f"Context must not be a symlink: {identifier}")
        if not path.exists():
            raise FileNotFoundError(f"Context does not exist: {identifier}")
        if not path.is_file():
            raise ValueError(f"Context is not a regular file: {identifier}")

    def _readDocument(self, path: Path, identifier: str) -> Mapping[str, object]:
        try:
            raw = path.read_bytes()
        except FileNotFoundError as error:
            raise FileNotFoundError(f"Context does not exist: {identifier}") from error
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"Context is not valid JSON: {identifier}") from error
        if not isinstance(document, Mapping):
            raise ValueError(f"Context document must be a mapping: {identifier}")
        return document

    def _publish(
        self, path: Path, directory: Path, document: Mapping[str, object],
    ) -> None:
        payload = json.dumps(
            document, ensure_ascii=False, indent=2, allow_nan=False,
        ) + "\n"
        descriptor, temporary = tempfile.mkstemp(
            prefix=".context-", suffix=".tmp", dir=directory,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                os.chmod(temporary, 0o600)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            os.chmod(path, 0o600)
            directoryDescriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directoryDescriptor)
            finally:
                os.close(directoryDescriptor)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
