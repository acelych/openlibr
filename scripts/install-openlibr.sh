#!/usr/bin/env bash
# Install OpenLibr into the selected existing Python environment.
set -Eeuo pipefail
trap 'printf "OpenLibr installation failed at line %s; see the error above.\n" "$LINENO" >&2' ERR

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
PYTHON_BIN="${PYTHON:-}"
CHECK_ONLY=false
usage() {
    printf '%s\n' 'Usage: scripts/setup.sh [--check] [--python /path/to/python]' \
        '  --check   Check requirements without changing files' \
        '  --python  Select an existing Python environment'
}
fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --check) CHECK_ONLY=true; shift ;;
        --python) (($# >= 2)) || fail '--python requires an interpreter path'; PYTHON_BIN="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "Unknown argument: $1" ;;
    esac
done
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python >/dev/null 2>&1; then PYTHON_BIN=python;
    elif command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3;
    else fail 'Python 3.11+ is required'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "Python not found: $PYTHON_BIN"
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || fail 'Python 3.11+ is required'
"$PYTHON_BIN" -m pip --version || fail 'pip is unavailable in the selected environment'
command -v git >/dev/null 2>&1 || fail 'Git is required for knowledge versioning'
git --version
[[ -f "$ROOT_DIR/pyproject.toml" && -f "$ROOT_DIR/openlibr/config.py" ]] || fail 'OpenLibr source files are missing'
"$PYTHON_BIN" - <<'PY'
import re
import shutil
import subprocess
import sys
print("Python: " + sys.executable)
print("Shared environment: " + sys.prefix)
for name, minimum in (("opencode", (1, 19, 4)), ("bwrap", None)):
    executable = shutil.which(name)
    if executable is None:
        print(f"Agent not ready: {name} not found; installation and deterministic CLI remain available")
        continue
    try:
        probe = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=10)
        version = probe.stdout.strip()
        if probe.returncode:
            print(f"Agent not ready: {name} version check failed" + (" (requires >= 1.19.4)" if minimum else ""))
        elif minimum is None:
            print(f"{name}: {version}")
        else:
            match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
            if match is None:
                print(f"Agent not ready: {name} returned an unrecognized version: {version!r} (requires >= 1.19.4)")
            elif tuple(int(part) for part in match.groups()) < minimum:
                print(f"Agent not ready: {name} version {version} is too old (requires >= 1.19.4)")
            else:
                print(f"{name}: {version}")
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        print(f"Agent not ready: unable to check {name} version")
PY
if [[ "$CHECK_ONLY" == true ]]; then
    printf 'Checks complete; no packages, configuration or shell files changed.\n'
    exit 0
fi

printf '\n[1/2] Installing OpenLibr into the selected Python environment\n'
"$PYTHON_BIN" -m pip install -e "$ROOT_DIR"
printf '\n[2/2] Initializing configuration and checking the command\n'
"$PYTHON_BIN" - <<'PY'
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sysconfig
from tempfile import NamedTemporaryFile

from openlibr.config import Config

home = Path.home()
config_path = home / ".config/openlibr/config.json"
if config_path.exists():
    config = Config.load(config_path)
    print("Preserved existing configuration: " + str(config.configFile))
else:
    config = Config(config_path, Config.defaults())
    config.save()
    print("Created default configuration: " + str(config.configFile))
entry = Path(sysconfig.get_path("scripts")) / "openlibr"
if not entry.is_file() or not os.access(entry, os.X_OK):
    raise SystemExit(f"Installed command not found: {entry}")
subprocess.run([str(entry), "--help"], check=True, stdout=subprocess.DEVNULL, timeout=10)

def publish(path, text, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, mode)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

found = shutil.which("openlibr")
if found is not None and Path(found).resolve() == entry.resolve():
    print("The installed openlibr is already on PATH.")
else:
    local_bin = home / ".local/bin"
    launcher = local_bin / "openlibr"
    marker = "#!/bin/sh\n# OpenLibr installer launcher\n"
    if launcher.exists() or launcher.is_symlink():
        if launcher.is_symlink() or not launcher.is_file() or not launcher.read_text(encoding="utf-8").startswith(marker):
            raise SystemExit(f"Refusing to overwrite an unrelated command: {launcher}")
    publish(launcher, marker + f'exec {shlex.quote(str(entry))} "$@"\n', 0o755)
    shell = Path(os.environ.get("SHELL", "/bin/bash")).name
    if shell == "bash":
        rc = home / ".bashrc"
    elif shell == "zsh":
        rc = Path(os.environ.get("ZDOTDIR", str(home))).expanduser() / ".zshrc"
    elif shell in {"sh", "dash", "ksh"}:
        rc = home / ".profile"
    else:
        rc = None
    path_line = f'export PATH={shlex.quote(str(local_bin))}:"$PATH"'
    block = f"# >>> OpenLibr PATH >>>\n{path_line}\n# <<< OpenLibr PATH <<<\n"
    if rc is not None:
        target = rc.resolve()
        text = target.read_text(encoding="utf-8") if target.exists() else ""
        if block not in text:
            if "# >>> OpenLibr PATH >>>" in text:
                raise SystemExit(f"Conflicting OpenLibr PATH settings; check: {rc}")
            mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
            publish(target, text + ("\n" if text and not text.endswith("\n") else "") + "\n" + block, mode)
        print(f"Shell configured: {rc}; open a new terminal or run:")
        print("  . " + shlex.quote(str(rc)))
    else:
        print(f"Created {launcher}; add {local_bin} to PATH using your shell's ({shell}) syntax.")
    print("Direct command: " + shlex.quote(str(launcher)))

from openlibr import Config
from openlibr.agent import AgentConfigBuilder

agentDirectory = Config.agentDirectory()
agentConfigFile = agentDirectory / "config.json"
try:
    AgentConfigBuilder.loadFrom(agentDirectory)
except FileNotFoundError:
    print(
        "Agent configuration missing: create it in LibView -> Agent 配置 "
        f"(POST /api/admin/agent) or explicitly at {agentConfigFile} before "
        "running a workflow."
    )
except Exception as error:
    print("Agent configuration was not loaded; the original file was left unchanged.")
    print(str(error))
print("Installation complete. Configuration: openlibr config; usage: openlibr --help")
PY
