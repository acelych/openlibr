"""Read-only process ownership, TCP and host interface observation."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import threading

import psutil

from .runs import ConfigBinding


TERMINAL_STATUSES = {"succeeded", "incomplete", "failed", "cancelled"}
TRANSITION_GRACE_SECONDS = 5.0
PROCESS_TIME_TOLERANCE_SECONDS = 2.0


def _utcFromTimestamp(value: float | None) -> str | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat(
            timespec="milliseconds",
        ).replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None


def _parseIsoSeconds(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _lockPath(statePath: Path) -> Path:
    return statePath.with_name(f".{statePath.name}.lock")


def _deviceKey(device: int) -> str:
    return f"{os.major(device):02x}:{os.minor(device):02x}"


def _lockHolders(lockPath: Path) -> tuple[bool | None, list[int], str | None]:
    try:
        info = lockPath.lstat()
    except FileNotFoundError:
        return False, [], None
    except OSError as error:
        return None, [], f"Unable to inspect the run lock: {type(error).__name__}"
    if not os.path.isfile(lockPath) or os.path.islink(lockPath):
        return None, [], "The run lock path is not a regular file"
    device = _deviceKey(info.st_dev)
    try:
        text = Path("/proc/locks").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, [], "Lock ownership is not observable: /proc/locks is unavailable"
    except (OSError, UnicodeError) as error:
        return None, [], f"Lock ownership is not observable: {type(error).__name__}"
    holders: list[int] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 6:
            continue
        owner = fields[4]
        if not owner.lstrip("-").isdigit():
            continue
        token = next((item for item in fields[5:8] if item.count(":") == 2), None)
        if token is None:
            continue
        try:
            majorMinor, inodeText = token.rsplit(":", 1)
            if majorMinor.lower() != device or int(inodeText) != info.st_ino:
                continue
            pid = int(owner)
        except ValueError:
            continue
        if pid > 0 and pid not in holders:
            holders.append(pid)
    return (bool(holders), holders, None)


def _processEvidence(pid: int, startedAt: object, configPath: Path) -> tuple[bool | None, str]:
    try:
        process = psutil.Process(pid)
        createTime = process.create_time()
        status = process.status()
        if status == psutil.STATUS_ZOMBIE:
            return False, f"Process {pid} is a zombie"
        try:
            command = process.cmdline()
        except (psutil.AccessDenied, psutil.ZombieProcess):
            return None, f"Process {pid} identity is visible but its command line is not readable"
        except psutil.NoSuchProcess:
            return False, f"Process {pid} is no longer present"
    except psutil.NoSuchProcess:
        return False, f"Process {pid} is no longer present"
    except psutil.AccessDenied:
        return None, f"Process {pid} identity is not readable"
    except (OSError, ValueError):
        return None, f"Process {pid} identity could not be verified"
    started = _parseIsoSeconds(startedAt)
    if started is None:
        return None, f"Run start time is missing or invalid; cannot compare with process {pid}"
    if createTime > started + PROCESS_TIME_TOLERANCE_SECONDS:
        return None, f"Process {pid} started after the published run state; PID may have been reused"
    configText = str(configPath)
    configDirectory = str(configPath.parent)
    joined = " ".join(str(item) for item in command)
    matches = (
        any(configText in str(item) or configDirectory in str(item) for item in command)
        or "openlibr" in joined
    )
    if not matches:
        return None, f"Process {pid} does not match the configured OpenLibr command"
    return True, f"State lock is held by process {pid}; identity, start time and command match"


class SystemProbe:
    """Observe locks, processes and interfaces without writing or locking them."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._interface_sample: tuple[float, dict[str, tuple[int, int]]] | None = None

    def observeOwner(
        self, statePath: Path | None, snapshot: dict | None, config: ConfigBinding,
    ) -> dict:
        if statePath is None:
            return {
                "status": "unknown",
                "pid": None,
                "evidence": "The configuration does not define a state path",
                "lockHeld": None,
            }
        lockHeld, holders, lockError = _lockHolders(_lockPath(statePath))
        stateStatus = snapshot.get("status") if isinstance(snapshot, dict) else None
        statePid = snapshot.get("pid") if isinstance(snapshot, dict) else None
        statePid = statePid if isinstance(statePid, int) and statePid > 0 else None
        if lockError is not None:
            return {
                "status": "unknown",
                "pid": holders[0] if holders else None,
                "evidence": lockError,
                "lockHeld": None,
            }
        if snapshot is None:
            if lockHeld is False:
                return {
                    "status": "stopped",
                    "pid": None,
                    "evidence": "No run state and no state lock holder",
                    "lockHeld": False,
                }
            if lockHeld is True:
                owner = holders[0] if holders else None
                return {
                    "status": "unknown",
                    "pid": owner,
                    "evidence": (
                        "The state lock is held but no published run state can be associated"
                        if owner is None
                        else f"The state lock is held by process {owner} but no published run state can be associated"
                    ),
                    "lockHeld": True,
                }
            return {
                "status": "unknown",
                "pid": None,
                "evidence": "Lock ownership is not observable",
                "lockHeld": None,
            }
        if not isinstance(stateStatus, str):
            return {
                "status": "unknown",
                "pid": None,
                "evidence": "The published run state has no usable status",
                "lockHeld": lockHeld,
            }
        if lockHeld is False:
            if stateStatus in TERMINAL_STATUSES:
                return {
                    "status": "stopped",
                    "pid": None,
                    "evidence": "The published run is terminal and no state lock holder exists",
                    "lockHeld": False,
                }
            updated = _parseIsoSeconds(snapshot.get("updatedAt"))
            now = datetime.now(timezone.utc).timestamp()
            if updated is not None and now - updated < TRANSITION_GRACE_SECONDS:
                return {
                    "status": "unknown",
                    "pid": None,
                    "evidence": "No lock holder is visible yet; the run snapshot was updated very recently",
                    "lockHeld": False,
                }
            return {
                "status": "stopped",
                "pid": None,
                "evidence": "No state lock holder; the last published run is stopped",
                "lockHeld": False,
            }
        if lockHeld is True:
            if not holders:
                return {
                    "status": "unknown",
                    "pid": None,
                    "evidence": "The state lock is held but its owner PID is not visible",
                    "lockHeld": True,
                }
            owner = holders[0]
            if stateStatus in TERMINAL_STATUSES:
                return {
                    "status": "unknown",
                    "pid": owner,
                    "evidence": "The published run is terminal but the state lock is still held",
                    "lockHeld": True,
                }
            if statePid is not None and owner != statePid:
                return {
                    "status": "unknown",
                    "pid": owner,
                    "evidence": (
                        f"State lock owner PID {owner} differs from the published run PID {statePid}"
                    ),
                    "lockHeld": True,
                }
            evidence, description = _processEvidence(owner, snapshot.get("startedAt"), config.path)
            if evidence is True:
                return {
                    "status": "running",
                    "pid": owner,
                    "evidence": description,
                    "lockHeld": True,
                }
            return {
                "status": "unknown",
                "pid": owner,
                "evidence": description,
                "lockHeld": True,
            }
        return {
            "status": "unknown",
            "pid": None,
            "evidence": "Lock ownership is not observable",
            "lockHeld": None,
        }

    @staticmethod
    def _formatAddress(value: object) -> str:
        if not isinstance(value, (tuple, list)) or len(value) < 2:
            return ""
        host, port = value[0], value[1]
        if not isinstance(host, str) or not isinstance(port, int):
            return ""
        if ":" in host:
            return f"[{host}]:{port}"
        return f"{host}:{port}"

    def _interfaces(self, observedAt: float) -> tuple[list[dict], list[str]]:
        issues: list[str] = []
        try:
            stats = psutil.net_if_stats()
            counters = psutil.net_io_counters(pernic=True)
        except (psutil.AccessDenied, OSError) as error:
            return [], [f"Host interface counters are unavailable: {type(error).__name__}"]
        with self._lock:
            previous = self._interface_sample
            self._interface_sample = (
                observedAt,
                {
                    name: (int(getattr(value, "bytes_recv", 0)), int(getattr(value, "bytes_sent", 0)))
                    for name, value in counters.items()
                },
            )
        result = []
        for name in sorted(counters):
            counter = counters[name]
            sample = stats.get(name)
            rxBytes = int(getattr(counter, "bytes_recv", 0))
            txBytes = int(getattr(counter, "bytes_sent", 0))
            rxRate = None
            txRate = None
            if previous is not None:
                elapsed = observedAt - previous[0]
                old = previous[1].get(name)
                if elapsed > 0 and old is not None:
                    oldRx, oldTx = old
                    if rxBytes >= oldRx:
                        rxRate = (rxBytes - oldRx) / elapsed
                    if txBytes >= oldTx:
                        txRate = (txBytes - oldTx) / elapsed
            result.append({
                "name": name,
                "state": "up" if sample is not None and sample.isup else "down",
                "rxBytes": rxBytes,
                "txBytes": txBytes,
                "rxRate": rxRate,
                "txRate": txRate,
            })
        return result, issues

    def _processTree(self, rootPid: int) -> tuple[list[dict], set[int], list[str]]:
        issues: list[str] = []
        processes: list[psutil.Process] = []
        try:
            root = psutil.Process(rootPid)
            processes = [root, *root.children(recursive=True)]
        except psutil.NoSuchProcess:
            return [], set(), [f"Confirmed process {rootPid} is no longer present"]
        except psutil.AccessDenied:
            return [], set(), [f"Confirmed process {rootPid} is not readable"]
        except (OSError, ValueError) as error:
            return [], set(), [f"Process tree is unavailable: {type(error).__name__}"]
        rows = []
        pids: set[int] = set()
        for process in processes:
            try:
                pid = process.pid
                name = process.name()
                status = process.status()
                parent = process.ppid()
                started = _utcFromTimestamp(process.create_time())
            except psutil.NoSuchProcess:
                continue
            except (psutil.AccessDenied, OSError):
                issues.append(f"Some details of process {process.pid} are not readable")
                continue
            pids.add(pid)
            rows.append({
                "pid": pid,
                "parentPid": parent if isinstance(parent, int) and parent > 0 else None,
                "name": name,
                "status": status,
                "startedAt": started,
            })
        rows.sort(key=lambda item: item["pid"])
        return rows, pids, issues

    @staticmethod
    def _connections(pids: set[int], names: dict[int, str]) -> tuple[list[dict], list[str]]:
        try:
            connections = psutil.net_connections(kind="tcp")
        except (psutil.AccessDenied, OSError) as error:
            return [], [f"TCP connection table is unavailable: {type(error).__name__}"]
        rows = []
        for connection in connections:
            if connection.pid not in pids:
                continue
            rows.append({
                "pid": connection.pid,
                "process": names.get(connection.pid),
                "local": SystemProbe._formatAddress(connection.laddr),
                "remote": SystemProbe._formatAddress(connection.raddr),
                "state": connection.status,
            })
        rows.sort(key=lambda item: (item["pid"], item["local"], item["remote"], item["state"]))
        return rows, []

    def observeConnections(self, liveness: dict, statePath: Path | None = None) -> dict:
        observedAt = datetime.now(timezone.utc).timestamp()
        interfaces, interfaceIssues = self._interfaces(observedAt)
        issues = list(interfaceIssues)
        status = liveness.get("status")
        processes: list[dict] = []
        connections: list[dict] = []
        note = (
            "TCP connections are shown only for the confirmed OpenLibr process tree. "
            "Host interface counters are host-wide. Neither TCP presence nor interface "
            "traffic proves a provider HTTP request succeeded."
        )
        if status == "running" and isinstance(liveness.get("pid"), int):
            processes, pids, processIssues = self._processTree(liveness["pid"])
            issues.extend(processIssues)
            names = {item["pid"]: item["name"] for item in processes}
            connections, connectionIssues = self._connections(pids, names)
            issues.extend(connectionIssues)
            statusText = (
                "observed"
                if not connectionIssues and not processIssues and not interfaceIssues
                else "unavailable"
            )
            label = "OpenLibr process tree and host interfaces"
        elif status == "stopped":
            statusText = "idle" if not interfaceIssues else "unavailable"
            label = "No confirmed running OpenLibr process; host interfaces only"
        else:
            statusText = "unavailable"
            label = "OpenLibr ownership is unknown; connections cannot be attributed"
        return {
            "observedAt": datetime.fromtimestamp(observedAt, timezone.utc).isoformat(
                timespec="milliseconds",
            ).replace("+00:00", "Z"),
            "status": statusText,
            "label": label,
            "liveness": liveness,
            "processes": processes,
            "connections": connections,
            "interfaces": interfaces,
            "issues": issues,
            "note": note,
        }
