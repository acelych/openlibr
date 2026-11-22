"""Interactive checkout installation manager, not part of the application CLI."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile


SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent


def select_interpreter(requested: str | None) -> str:
    if requested is not None:
        if not requested.strip():
            raise ValueError("--python requires an interpreter path")
        selected = requested
    else:
        selected = os.environ.get("PYTHON") or sys.executable
    # Preserve the caller's lexical path; resolving a venv symlink can select its base environment.
    return shutil.which(selected) or selected


def interpreter_scripts(python: str) -> Path:
    # Ask the selected environment rather than the process running this manager.
    result = subprocess.run(
        [python, "-c", 'import sysconfig; print(sysconfig.get_path("scripts"))'],
        capture_output=True, text=True, check=True,
    )
    return Path(result.stdout.strip())


def git(*args: str) -> subprocess.CompletedProcess[str] | None:
    if shutil.which("git") is None:
        return None
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def source_version() -> dict:
    head = git("rev-parse", "--verify", "HEAD")
    status = git("status", "--porcelain")
    commit = head.stdout.strip() if head is not None and head.returncode == 0 else None
    if commit is not None and not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        commit = None
    return {"source": str(ROOT), "commit": commit,
             "dirty": bool(status.stdout) if status is not None and status.returncode == 0 else None}


def describe_version(record: dict | None) -> str:
    if not record or not record.get("commit"):
        return "unknown"
    commit = record["commit"]
    if record.get("source") == str(ROOT):
        description = git("describe", "--tags", commit)
        if description is not None and description.returncode == 0:
            return f"{description.stdout.strip()} ({commit})"
    return commit


def relationship(current: dict, previous: dict | None) -> str:
    if not previous or previous.get("source") != current["source"]:
        return "unknown (no matching installation receipt)"
    old, new = previous.get("commit"), current["commit"]
    if not old or not new or not re.fullmatch(r"[0-9a-f]{40,64}", old):
        return "unknown (commit unavailable)"
    if old == new:
        return "same commit"
    exists = git("cat-file", "-e", old + "^{commit}")
    if exists is None or exists.returncode:
        return "unknown (installed commit is absent from local history)"
    older = git("merge-base", "--is-ancestor", old, new)
    newer = git("merge-base", "--is-ancestor", new, old)
    if older is not None and older.returncode == 0:
        return "checkout is newer (update available)"
    if newer is not None and newer.returncode == 0:
        return "installed commit is newer (installing this checkout is a downgrade)"
    if older is not None and newer is not None and older.returncode == newer.returncode == 1:
        return "diverged histories (neither commit is newer)"
    return "unknown (history comparison failed)"


def publish(path: Path, receipts: dict) -> None:
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(receipts, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def reset_configurations(python: str) -> None:
    """Delete OpenLibr and Agent configuration files, preserving contexts/library."""
    candidates = [Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "openlibr" / "config.json"]
    try:
        result = subprocess.run(
            [python, "-c", "from openlibr.agent import AgentConfig; print(AgentConfig.adapterDirectory() / 'config.json')"],
            capture_output=True, text=True, check=True,
        )
        agent_path = Path(result.stdout.strip()) if result.stdout.strip() else None
    except (OSError, subprocess.CalledProcessError):
        agent_path = Path.home() / ".agents" / "adapter" / "config.json"
    if agent_path is not None:
        candidates.append(agent_path)
    for path in candidates:
        for target in (path, path.with_name("." + path.name + ".lock")):
            try:
                target.unlink()
                print(f"Removed configuration: {target}")
            except FileNotFoundError:
                pass


def main() -> int:
    parser = argparse.ArgumentParser(prog="scripts/setup.sh",
                                     description="Install, update, reinstall or uninstall from this checkout.")
    parser.add_argument("--python", help="Existing Python interpreter (also accepts PYTHON)")
    parser.add_argument("--component", choices=("openlibr", "libview", "all"), default="all",
                        help="Components to manage (default: all)")
    parser.add_argument("--action", choices=("install", "update", "reinstall", "reinstall-reset", "uninstall", "status"),
                        help="Explicit action for non-interactive use")
    parser.add_argument("--check", action="store_true", help="Check requirements without changing anything")
    args = parser.parse_args()
    python = select_interpreter(args.python)
    subprocess.run([python, "-m", "pip", "--version"], check=True)
    receipt_path = interpreter_scripts(python) / ".openlibr-installation.json"
    receipts = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path.exists() else {}
    if not isinstance(receipts, dict) or any(
        key not in {"openlibr", "libview"} or not isinstance(value, dict)
        or not isinstance(value.get("source"), str)
        or (value.get("commit") is not None and (
            not isinstance(value["commit"], str) or not re.fullmatch(r"[0-9a-f]{40,64}", value["commit"])
        ))
        or (value.get("dirty") is not None and not isinstance(value["dirty"], bool))
        for key, value in receipts.items()
    ):
        raise ValueError(f"Invalid installation receipt: {receipt_path}")
    components = ["openlibr", "libview"] if args.component == "all" else [args.component]
    installed = {name: subprocess.run([python, "-m", "pip", "show", name],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
                 for name in ("openlibr", "libview")}
    current = source_version()
    print(f"\nPython: {python}\nCheckout: {ROOT}\nCurrent commit: {describe_version(current)}", flush=True)
    print(f"Working tree: {'modified' if current['dirty'] else 'clean' if current['dirty'] is False else 'unknown'}")
    print("Editable installation: source edits take effect immediately; receipts identify the last successful setup.")
    for name in components:
        previous = receipts.get(name)
        print(f"\n{name}: {'installed' if installed[name] else 'not installed'}")
        print(f"  Last installed commit: {describe_version(previous)}")
        if previous:
            print(f"  Installed from: {previous.get('source', 'unknown')}; modified at setup: {previous.get('dirty', 'unknown')}")
        print(f"  Version relationship: {relationship(current, previous) if installed[name] else 'not installed'}")
    if args.action == "status":
        return 0
    action = args.action
    if args.check:
        action = action or "install"
    elif action is None:
        if not any(installed[name] for name in components):
            action = "install"
            print("\nFirst setup: installing automatically.")
        else:
            print("\n1) Update from this checkout\n2) Reinstall from this checkout\n3) Reinstall and delete configuration\n4) Uninstall\n5) Exit", flush=True)
            try:
                choice = input("Select [1-5] (default: 5): ").strip()
            except EOFError:
                raise ValueError("No interactive input; pass --action for unattended use") from None
            if choice in {"", "5"}:
                return 0
            action = {"1": "update", "2": "reinstall", "3": "reinstall-reset", "4": "uninstall"}.get(choice)
            if action is None:
                raise ValueError("Invalid selection; expected 1, 2, 3, 4 or 5")
    if action == "install" and any(installed[name] for name in components):
        action = "reinstall"
    if action == "update":
        for name in components:
            relation = relationship(current, receipts.get(name))
            if installed[name] and not (relation == "same commit" or relation.startswith("checkout is newer")):
                raise ValueError(f"Cannot update {name}: {relation}. Use reinstall to explicitly replace it.")
    if action == "uninstall":
        if "openlibr" in components and "libview" not in components and installed["libview"]:
            raise ValueError("LibView depends on OpenLibr; uninstall LibView first or select --component all")
        components.reverse()
    elif "libview" in components and "openlibr" not in components and not installed["openlibr"]:
        components.insert(0, "openlibr")
        print("\nOpenLibr is required by LibView and will be installed first.")
    # Preflight the whole selected scope before the first install/build mutation.
    print(f"\nSelected action: {action}{' (check only)' if args.check else ''}", flush=True)
    if action == "reinstall-reset" and not args.check:
        reset_configurations(python)
    worker_action = "uninstall" if action == "uninstall" else "install"
    for name in components:
        subprocess.run(["/bin/bash", str(SCRIPTS / f"{worker_action}-{name}.sh"),
                        "--python", python, "--check"], check=True)
    if args.check:
        return 0
    for name in components:
        print(f"\n{action.capitalize()}: {name}", flush=True)
        subprocess.run(["/bin/bash", str(SCRIPTS / f"{worker_action}-{name}.sh"),
                        "--python", python], check=True)
        if action == "uninstall":
            receipts.pop(name, None)
        else:
            receipts[name] = current.copy()
        publish(receipt_path, receipts)
    print("\nSetup complete.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        sys.exit(1)
