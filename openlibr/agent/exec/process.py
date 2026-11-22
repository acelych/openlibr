"""Shared subprocess lifetime, cancellation and streaming. No vendor semantics."""

from dataclasses import dataclass
import math
import os
from queue import Queue, Empty
import signal
import subprocess
from threading import Thread
from time import monotonic
from typing import Callable, Mapping

from .environment import ExecutionEnvironment


@dataclass(frozen=True)
class ProcessExecution:
    """One bounded child-process result owned by the exec layer."""

    status: str
    returncode: int | None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"exited", "timed_out", "cancelled", "failed"}:
            raise ValueError(f"Unknown process execution status: {self.status}")
        if self.returncode is not None and type(self.returncode) is not int:
            raise TypeError("Process returncode must be an integer or None")
        if not isinstance(self.stdout, str) or not isinstance(self.stderr, str):
            raise TypeError("Process output must be text")
        if self.error is not None and not isinstance(self.error, str):
            raise TypeError("Process error must be text or None")


class ProcessRunner:
    """Run processes inside one ExecutionEnvironment scope.

    The runner projects the configured workspace, environment overrides and
    sandbox bindings itself, so adapters never assemble ``cwd`` or a complete
    environment. A command issued outside an open run scope gets its own
    private scope for the lifetime of that command, which keeps bounded
    discovery calls independent from a session run.
    """

    def __init__(self, execution: ExecutionEnvironment) -> None:
        self._execution = execution

    def run(
        self, command: list[str], *, input: str,
        timeout: float | None = None,
        cancellation: Callable[[], bool] | None = None,
        onLine: Callable[[str], None] | None = None,
        environment: Mapping[str, str] | None = None,
        encodingErrors: str = "strict",
    ) -> ProcessExecution:
        if timeout is not None and (
            isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0
        ):
            raise ValueError("timeout must be finite and positive")
        if not isinstance(encodingErrors, str) or encodingErrors not in {"strict", "replace"}:
            raise ValueError("encodingErrors must be 'strict' or 'replace'")
        if not isinstance(input, str):
            raise TypeError("input must be a string")
        try:
            input.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("input must be UTF-8 encodable") from error
        if cancellation is not None and cancellation():
            return ProcessExecution("cancelled", None)
        if environment is not None and not isinstance(environment, Mapping):
            raise TypeError("environment overrides must be a mapping")
        if not self._execution._active:
            with self._execution:
                return self._run(
                    command, input, timeout, cancellation, onLine,
                    environment, encodingErrors,
                )
        return self._run(
            command, input, timeout, cancellation, onLine,
            environment, encodingErrors,
        )

    def _run(
        self, command: list[str], input: str,
        timeout: float | None,
        cancellation: Callable[[], bool] | None,
        onLine: Callable[[str], None] | None,
        environment: Mapping[str, str] | None,
        encodingErrors: str,
    ) -> ProcessExecution:
        try:
            values = self._execution.environment(environment)
            command = self._execution._command(list(command))
            process = subprocess.Popen(
                command, cwd=self._execution.env.workspace, env=values,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors=encodingErrors,
                start_new_session=True,
            )
        except OSError as error:
            return ProcessExecution("failed", None, error=str(error))
        queue = Queue()
        stdout, stderr = [], []
        readErrors = []

        def read(stream, destination, notify, name):
            try:
                for line in stream:
                    destination.append(line)
                    if notify:
                        queue.put(line)
            except (UnicodeDecodeError, OSError) as error:
                readErrors.append((name, error))
                queue.put((name, error))
            finally:
                stream.close()
                if notify:
                    queue.put(None)

        def write():
            try:
                process.stdin.write(input)
                process.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        readers = [
            Thread(target=read, args=(process.stdout, stdout, True, "stdout"), daemon=True),
            Thread(target=read, args=(process.stderr, stderr, False, "stderr"), daemon=True),
            Thread(target=write, daemon=True),
        ]
        for thread in readers:
            thread.start()
        deadline = None if timeout is None else monotonic() + timeout
        status, error, drained = "exited", None, False
        try:
            while not drained or process.poll() is None:
                if cancellation is not None and cancellation():
                    status = "cancelled"
                    break
                if deadline is not None and monotonic() >= deadline:
                    status = "timed_out"
                    break
                try:
                    wait = 0.05 if deadline is None else min(0.05, max(0.001, deadline - monotonic()))
                    line = queue.get(timeout=wait)
                except Empty:
                    continue
                if line is None:
                    drained = True
                elif isinstance(line, tuple) and len(line) == 2 and isinstance(line[1], BaseException):
                    name, exception = line
                    raise RuntimeError(f"{name} read failed: {exception}") from exception
                elif onLine is not None:
                    onLine(line)
        except KeyboardInterrupt:
            status = "cancelled"
        except Exception as exception:
            status, error = "failed", str(exception)
        finally:
            if status != "exited":
                self._terminate(process)
            process.wait()
            for thread in readers:
                thread.join(timeout=2)
            if status == "exited" and readErrors:
                name, exception = readErrors[0]
                status, error = "failed", f"{name} read failed: {exception}"
        if status == "exited" and process.returncode != 0:
            error = f"Process exited with code {process.returncode}"
        return ProcessExecution(status, process.returncode, "".join(stdout), "".join(stderr), error)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        # Descendants can keep pipes open after the parent has exited.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
