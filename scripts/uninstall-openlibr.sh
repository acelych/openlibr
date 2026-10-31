#!/usr/bin/env bash
# Uninstall the application; never delete OpenLibr configuration or knowledge.
set -Eeuo pipefail
trap 'printf "OpenLibr uninstallation failed at line %s; see the error above.\n" "$LINENO" >&2' ERR
PYTHON_BIN="${PYTHON:-}"
CHECK_ONLY=false
usage() {
    printf '%s\n' 'Usage: scripts/setup.sh --action uninstall [--check] [--python /path/to/python]' \
        '  --check   Show scope without uninstalling' \
        '  --python  Select the Python environment used for installation'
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
    else fail 'Select the Python interpreter used for installation'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "Python not found: $PYTHON_BIN"
"$PYTHON_BIN" -m pip --version || fail 'pip is unavailable in the selected environment'
printf 'Scope: openlibr in the selected Python environment and installer-owned launchers.\n'
printf 'Preserving configuration, knowledge, logs, checkpoints, source and shared dependencies.\n'
if [[ "$CHECK_ONLY" == true ]]; then
    printf 'Checks complete; no files or packages changed.\n'
    exit 0
fi
if "$PYTHON_BIN" -m pip show openlibr >/dev/null 2>&1; then
    "$PYTHON_BIN" -m pip uninstall -y openlibr
else
    printf 'OpenLibr is not installed; checking for leftover launchers.\n'
fi
"$PYTHON_BIN" - <<'PY'
import os
from pathlib import Path
import shlex
import stat
import sysconfig
from tempfile import NamedTemporaryFile

home = Path.home()
local_bin = home / ".local/bin"
launcher = local_bin / "openlibr"
marker = "#!/bin/sh\n# OpenLibr installer launcher\n"
entry = Path(sysconfig.get_path("scripts")) / "openlibr"
expected = marker + f'exec {shlex.quote(str(entry))} "$@"\n'
if launcher.is_file() and not launcher.is_symlink():
    try:
        if launcher.read_text(encoding="utf-8") == expected:
            launcher.unlink()
            print("Removed installer launcher: " + str(launcher))
    except UnicodeError:
        pass

path_line = f'export PATH={shlex.quote(str(local_bin))}:"$PATH"'
block = f"# >>> OpenLibr PATH >>>\n{path_line}\n# <<< OpenLibr PATH <<<\n"
# Other environments or applications may still use this shared command directory.
shared = local_bin.exists() and any(local_bin.iterdir())
if not shared:
    candidates = {home / ".bashrc", home / ".zshrc", home / ".profile",
                  Path(os.environ.get("ZDOTDIR", str(home))).expanduser() / ".zshrc"}
    for rc in candidates:
        target = rc.resolve()
        if not target.is_file():
            continue
        text = target.read_text(encoding="utf-8")
        if block not in text:
            continue
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
                temporary = Path(stream.name)
                os.chmod(temporary, stat.S_IMODE(target.stat().st_mode))
                stream.write(text.replace(block, ""))
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        print("Removed installer PATH block: " + str(rc))
else:
    print("Other commands remain in the user bin directory; preserving shared PATH settings.")
print("OpenLibr uninstalled; configuration and knowledge preserved.")
PY
