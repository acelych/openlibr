"""Helpers for the live OpenCode end-to-end test.

The module only uses the standard library plus pytest. It never imports
OpenLibr business modules; independence is verified in a clean subprocess.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

MINIMUM_OPENCODE = "1.19.4"
ROUND_TIMEOUT = 480
EXCLUDED_TREE_PARTS = frozenset({"__pycache__", ".pytest_cache"})
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def versionNumber(value: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(value.strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.groups())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describeEvents(events: list[tuple[str, str]], limit: int = 300) -> str:
    described = [
        f"{kind}:{content[:limit]}"
        for kind, content in events
    ]
    return " | ".join(described)


def describeTexts(texts: list[str], limit: int = 500) -> str:
    return " | ".join(text[:limit] for text in texts)


def treeDigest(root: Path) -> dict[str, str]:
    digest: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name for name in dirnames if name not in EXCLUDED_TREE_PARTS
        )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            relative = path.relative_to(root).as_posix()
            if any(part in EXCLUDED_TREE_PARTS for part in relative.split("/")):
                continue
            if path.is_symlink() or not path.is_file():
                digest[relative] = "non-regular"
                continue
            digest[relative] = sha256(path)
    return digest


def treeChanges(
    before: dict[str, str], after: dict[str, str],
) -> list[str]:
    return sorted(
        name
        for name in set(before) | set(after)
        if before.get(name) != after.get(name)
    )


def snapshotHome(base: Path) -> dict[str, tuple[int, int]] | None:
    if not base.is_dir():
        return None
    snapshot: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            relative = path.relative_to(base).as_posix()
            stat = path.lstat()
            snapshot[relative] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def pythonResources() -> tuple[Path, ...]:
    import sysconfig

    executable = Path(sys.executable)
    candidates: list[Path] = [executable, executable.resolve()]
    for name in ("stdlib", "platstdlib"):
        value = sysconfig.get_path(name)
        if not value:
            continue
        path = Path(value)
        if not path.exists():
            continue
        candidates.append(path)
        dynamic = path / "lib-dynload"
        if dynamic.exists():
            candidates.append(dynamic)
    libdir = sysconfig.get_config_var("LIBDIR")
    if libdir:
        directory = Path(libdir)
        if directory.exists():
            candidates.append(directory)
        for name in ("LDLIBRARY", "INSTSONAME", "LIBRARY", "PY3LIBRARY"):
            value = sysconfig.get_config_var(name)
            if not value:
                continue
            library = directory / value
            if library.exists():
                candidates.extend((library, library.resolve()))
    unique: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        lexical = path if path.is_absolute() else path.absolute()
        if not lexical.exists() or lexical in seen:
            continue
        seen.add(lexical)
        unique.append(lexical)
    return tuple(unique)


def preflight(requireSandbox: bool = True) -> dict[str, Path]:
    if os.environ.get("OPENLIBR_LIVE") != "1":
        pytest.skip("set OPENLIBR_LIVE=1 to run the live real-model test")

    problems: list[str] = []
    opencode = shutil.which("opencode")
    if opencode is None:
        problems.append("opencode is not on PATH")
    else:
        try:
            version = subprocess.run(
                [opencode, "--version"],
                capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            problems.append(
                f"opencode --version failed: {type(error).__name__}"
            )
        else:
            reported = version.stdout.strip() or version.stderr.strip()
            detected = versionNumber(reported)
            minimum = versionNumber(MINIMUM_OPENCODE)
            if (
                version.returncode != 0
                or detected is None or minimum is None
                or detected < minimum
            ):
                problems.append(
                    f"OpenCode {MINIMUM_OPENCODE} or newer required; found "
                    f"{reported or f'exit {version.returncode}'}"
                )

    if requireSandbox and shutil.which("bwrap") is None:
        problems.append("bwrap is not on PATH")

    home = Path.home()
    expected = {
        "plugin": home / ".config/opencode/plugins/cannwork-auth.js",
        "nodeModules": home / ".config/opencode/node_modules",
        "package": home / ".config/opencode/package.json",
        "lock": home / ".config/opencode/package-lock.json",
        "auth": home / ".local/share/opencode/auth.json",
        "session": home / ".local/share/opencode/session.json",
    }
    resources: dict[str, Path] = {}
    for label, path in expected.items():
        if not path.exists():
            problems.append(f"missing {label}: {path}")
            continue
        wantsDirectory = label == "nodeModules"
        if wantsDirectory and not path.is_dir():
            problems.append(f"{label} is not a directory: {path}")
            continue
        if not wantsDirectory and not path.is_file():
            problems.append(f"{label} is not a regular file: {path}")
            continue
        resources[label] = path

    if problems:
        pytest.fail(
            "OPENLIBR_LIVE=1 requires a complete live environment; "
            + "; ".join(problems)
        )
    return resources


def stageCredentials(
    resources: dict[str, Path], root: Path,
) -> tuple[dict[str, Path], Path]:
    """Stage OpenCode credentials under an isolated XDG data home.

    The sandbox projects declared paths at their original locations, so the
    staged files are placed where OpenCode reads ``auth.json`` and
    ``session.json``.  The returned data home is declared read-only to the run.
    """
    dataHome = root / "credentials" / "data"
    directory = dataHome / "opencode"
    directory.mkdir(parents=True, mode=0o700)
    os.chmod(dataHome, 0o700)
    os.chmod(directory, 0o700)
    staged: dict[str, Path] = {}
    for label in ("auth", "session"):
        source = resources[label]
        target = directory / source.name
        target.write_bytes(source.read_bytes())
        os.chmod(target, 0o600)
        staged[label] = target
    return staged, dataHome


def assertCleanImport(repo: Path) -> None:
    code = """
import sys
sys.path.insert(0, __REPO__)
import openlibr.agent
extra = sorted(
    name for name in sys.modules
    if name.startswith("openlibr.")
    and name != "openlibr.agent"
    and not name.startswith("openlibr.agent.")
)
if extra:
    print("\\n".join(extra))
    raise SystemExit(1)
""".replace("__REPO__", json.dumps(str(repo)))
    process = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=str(repo), capture_output=True, text=True, timeout=120,
    )
    assert process.returncode == 0, (
        "clean subprocess imported business modules; "
        f"rc={process.returncode} stdout={process.stdout[-1000:]!r} "
        f"stderr={process.stderr[-2000:]!r}"
    )


def runRound(agent, context, message: str):
    cancellation = threading.Event()
    watchdog = threading.Timer(ROUND_TIMEOUT, cancellation.set)
    watchdog.daemon = True
    watchdog.start()
    events: list[tuple[str, str]] = []
    context.setCancellation(cancellation)
    context.setObserver(lambda kind, content: events.append((kind, content)))
    try:
        result = agent.run(context, message)
    finally:
        watchdog.cancel()
        context.setCancellation(None)
        context.setObserver(None)
    if cancellation.is_set() and result.status != "succeeded":
        raise AssertionError(
            f"live round exceeded the {ROUND_TIMEOUT}s test watchdog; "
            f"status={result.status} error={result.error!r} "
            f"events={describeEvents(events)}"
        )
    return result, events


def toolTexts(events: list[tuple[str, str]]) -> list[str]:
    return [content for kind, content in events if kind == "tool"]


def _commandEvidence(text: str) -> str:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(value, dict):
        return text
    arguments = value.get("arguments")
    if isinstance(arguments, dict):
        return json.dumps(arguments, ensure_ascii=False)
    if arguments is not None:
        return json.dumps(arguments, ensure_ascii=False)
    return text


def assertPytestToolEvidence(
    events: list[tuple[str, str]], expected: str, label: str,
) -> None:
    texts = toolTexts(events)
    assert texts, f"{label}: no tool events; events={describeEvents(events)}"
    pytestTools = [
        text for text in texts if "pytest" in _commandEvidence(text).lower()
    ]
    assert pytestTools, (
        f"{label}: no tool command mentioned pytest; "
        f"tools={describeTexts(texts)}"
    )
    assert any(expected.lower() in text.lower() for text in pytestTools), (
        f"{label}: no pytest tool output contained {expected!r}; "
        f"pytest tools={describeTexts(pytestTools)}"
    )


def assertLastAssistant(document, text: str, label: str) -> None:
    entries = document["body"]["entries"]
    assistants = [entry for entry in entries if entry.get("role") == "assistant"]
    assert assistants, (
        f"{label}: no assistant entry; roles="
        f"{[entry.get('role') for entry in entries]}"
    )
    content = assistants[-1].get("content")
    assert isinstance(content, dict) and content.get("type") == "text", (
        f"{label}: last assistant content is not text: {content!r}"
    )
    value = content.get("text")
    assert isinstance(value, str) and value.strip() == text.strip(), (
        f"{label}: last assistant entry does not match result text; "
        f"entry={value[:500]!r} result={text[:500]!r}"
    )
