"""The configured work subject and its result value."""

from collections.abc import Mapping
from copy import deepcopy
import json
import os
import tempfile
from pathlib import Path
from threading import Lock
from uuid import uuid4

from .utils.config import AgentConfig, AgentRuntime, ModelSpec
from .utils.configbuilder import AgentConfigBuilder
from .utils.context import AgentContext


class AgentResult:
    """Read-only snapshot of one run; diagnostics stay in events and logs."""

    _statuses = frozenset({"succeeded", "failed", "cancelled", "unsupported"})
    _error_kinds = frozenset({None, "harness", "unsupported", "cancelled", "artifact"})

    def __init__(
        self,
        status: str,
        text: str = "",
        error: str | None = None,
        artifacts: Mapping[str, Path] | None = None,
        turns: int = 0,
        errorKind: str | None = None,
    ) -> None:
        if status not in self._statuses:
            raise ValueError(f"Invalid agent result status: {status}")
        if not isinstance(text, str):
            raise TypeError("Agent result text must be a string")
        if error is not None and not isinstance(error, str):
            raise TypeError("Agent result error must be a string or None")
        if artifacts is not None and not isinstance(artifacts, Mapping):
            raise TypeError("Agent result artifacts must be a mapping")
        if type(turns) is not int:
            raise TypeError("Agent result turns must be an integer")
        if errorKind not in self._error_kinds:
            raise ValueError(f"Invalid agent result error kind: {errorKind}")
        self._status = status
        self._text = text
        self._error = error
        self._artifacts = dict(artifacts or {})
        self._turns = turns
        self._error_kind = errorKind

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
    def turns(self) -> int:
        return self._turns

    @property
    def errorKind(self) -> str | None:
        return self._error_kind

    @property
    def complete(self) -> bool:
        return self._status == "succeeded"


class Agent:
    """A configured work subject; the active Harness performs each run."""

    def __init__(self, builder: AgentConfigBuilder) -> None:
        if not isinstance(builder, AgentConfigBuilder):
            raise TypeError("Agent requires an AgentConfigBuilder")
        self._runtime = builder.runtime()
        self._cfg = builder.build()
        self._run_lock = Lock()
        self._context_save_lock = Lock()
        self._harness = self._buildHarness()
        catalog = tuple(self._harness.listModels())
        for candidate in catalog:
            if not isinstance(candidate, ModelSpec):
                raise ValueError(
                    "Harness model catalog must contain ModelSpec values"
                )
        configured = self._cfg.model()
        if configured is not None and not any(
            candidate.provider == configured.provider
            and candidate.name == configured.name
            for candidate in catalog
        ):
            raise ValueError(
                "Configured model was not discovered by the harness: "
                f"{configured.provider}/{configured.name}"
            )

    def _buildHarness(self):
        impl = self._cfg.harness.impl
        harness = impl(self._cfg, self._runtime)
        if harness.runtime != self._runtime:
            raise ValueError(
                "Harness construction did not preserve the Agent runtime"
            )
        return harness

    @property
    def cfg(self) -> AgentConfig:
        return deepcopy(self._cfg)

    @property
    def runtime(self) -> AgentRuntime:
        return self._runtime

    def toBuilder(self) -> AgentConfigBuilder:
        """Return a builder seeded with both the static config and this runtime.

        Unlike ``AgentConfig.toBuilder()``, which is static-only, the derived
        builder keeps the workspace, adapter directory, environment and exec
        policy used by this Agent.
        """
        builder = AgentConfigBuilder(self._cfg)
        builder.paths.workspace(self._runtime.paths.workspace)
        builder.paths.adapter(self._runtime.paths.adapter)
        builder.environment.update(self._runtime.environment)
        builder.exec.policy(self._runtime.exec)
        return builder

    def newContext(self, base: Path | str | None = None) -> AgentContext:
        location = self._runtime.paths.workspace if base is None else base
        return AgentContext(uuid4().hex, location)

    def loadContext(self, id: str) -> AgentContext:
        path = self._contextPath(id)
        self._requireRegularFile(path, id)
        document = self._readDocument(path, id)
        context = AgentContext.fromDocument(document)
        context.validate()
        if context.id != id:
            raise ValueError(f"Context id does not match its file: {id}")
        return context

    def saveContext(self, context: AgentContext) -> None:
        if not isinstance(context, AgentContext):
            raise TypeError("saveContext requires an AgentContext")
        context.validate()
        identifier = self._validateContextId(context.id)
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Cannot save context while the agent is running")
        try:
            with self._context_save_lock:
                self._saveContextLocked(context, identifier)
        finally:
            self._run_lock.release()

    def _saveContextLocked(self, context: AgentContext, identifier: str) -> None:
        directory = self._contextDirectory()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        path = directory / f"{identifier}.json"
        if os.path.lexists(path):
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Context target is not a regular file: {identifier}")
            existing = AgentContext.fromDocument(self._readDocument(path, identifier))
            if existing.id != identifier:
                raise ValueError(
                    f"Context id does not match its file: {identifier}"
                )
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

    def run(self, context: AgentContext, message: str) -> AgentResult:
        if not isinstance(context, AgentContext):
            raise TypeError("Agent run requires an AgentContext")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("Agent run requires a nonempty message")
        variables = context.environment()
        cancellation = context.cancellation()
        capabilities = set(context.requiredCapabilities())
        onEvent = context.observer()

        self._harness._validateRunInputs(
            context,
            cancellation=cancellation,
            environment=variables,
            requiredFeatures=capabilities,
            onEvent=onEvent,
        )

        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Agent does not support overlapping runs")
        contextAcquired = False
        try:
            if not context._run_lock.acquire(blocking=False):
                raise RuntimeError(
                    "Agent context is already in use by another run"
                )
            contextAcquired = True
            before = set(context.turnIds())
            context.appendUser(message)
            failure: Exception | None = None
            try:
                self._harness._runInContext(
                    context,
                    cancellation=cancellation,
                    environment=variables,
                    requiredFeatures=capabilities,
                    onEvent=onEvent,
                )
            except Exception as error:
                # The base harness records run-time failures as a terminal
                # result; they must not escape the Agent run.
                failure = error
            status = self._harness.status
            error = self._harness.error
            errorKind = self._harness.errorKind
            if failure is not None and status not in {
                "failed", "cancelled", "unsupported",
            }:
                # A failure before the run started must never be reported with
                # the harness's previous state (including ``created``).
                status = "failed"
                error = f"{type(failure).__name__}: {failure}"
                errorKind = "harness"
            return AgentResult(
                status,
                self._harness.text,
                error,
                self._harness.artifacts,
                len(set(context.turnIds()) - before),
                errorKind=errorKind,
            )
        finally:
            if contextAcquired:
                context.setCancellation(None)
                context.setObserver(None)
                context.setEnvironment(None)
                context.setRequiredCapabilities(None)
                context._run_lock.release()
            self._run_lock.release()

    def tokenUsage(self, context: AgentContext, unit: str = "tokens"):
        if not self._run_lock.acquire(blocking=False):
            raise RuntimeError("Cannot count tokens while the agent is running")
        try:
            return self._harness.tokenUsage(context, unit)
        finally:
            self._run_lock.release()

    def model(self) -> ModelSpec | None:
        return self._cfg.model()

    def _contextDirectory(self) -> Path:
        return AgentConfig.contextDirectory(self._runtime.paths.adapter)

    def _validateContextId(self, identifier: str) -> str:
        return AgentContext.validateId(identifier)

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
