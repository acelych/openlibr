#!/usr/bin/env bash
# Install into OpenLibr's current Python environment, without creating a venv.
set -Eeuo pipefail
trap 'printf "Installation failed at line %s; see the error above.\n" "$LINENO" >&2' ERR

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
LIBVIEW_DIR="$ROOT_DIR/libview"
CHECK_ONLY=false
PYTHON_BIN="${PYTHON:-}"

usage() {
    printf '%s\n' \
        'Usage: scripts/setup.sh --component libview [--check] [--python /path/to/python]' \
        '  --check   Check requirements without installing or building' \
        '  --python  Select an existing Python environment'
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

while (($#)); do
    case "$1" in
        --check) CHECK_ONLY=true; shift ;;
        --python)
            (($# >= 2)) || fail '--python requires an interpreter path'
            PYTHON_BIN="$2"; shift 2 ;;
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
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || fail 'Python 3.11+ is required'
"$PYTHON_BIN" -m pip --version || fail 'pip is unavailable in the selected environment'
"$PYTHON_BIN" -c 'import sys; print("Python: " + sys.executable); print("Shared environment: " + sys.prefix)'

for tool in node npm git; do
    command -v "$tool" >/dev/null 2>&1 || fail "Tool not found: $tool"
done
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 19) ? 0 : 1)' \
    || fail 'Node.js 20.19+ is required (newer major versions are supported)'
printf 'Node.js: '; node --version
printf 'npm: '; npm --version
git --version

[[ -f "$ROOT_DIR/pyproject.toml" && -f "$ROOT_DIR/openlibr/config.py" ]] \
    || fail 'OpenLibr source not found; preserve the repository directory layout'
for path in backend/pyproject.toml frontend/package.json frontend/package-lock.json; do
    [[ -f "$LIBVIEW_DIR/$path" ]] || fail "Missing file: $LIBVIEW_DIR/$path"
done
if [[ "$CHECK_ONLY" == true ]]; then
    printf 'Checks passed; no installation or build performed.\n'
    exit 0
fi

printf '\n[1/3] Installing the LibView backend into the selected Python environment\n'
"$PYTHON_BIN" -m pip install -e "$LIBVIEW_DIR/backend"
printf '\n[2/3] Installing locked frontend dependencies (including build tools)\n'
npm --prefix "$LIBVIEW_DIR/frontend" ci --include=dev
printf '\n[3/3] Building the frontend\n'
npm --prefix "$LIBVIEW_DIR/frontend" run build
[[ -f "$LIBVIEW_DIR/frontend/dist/index.html" ]] || fail 'Build did not produce dist/index.html'

SCRIPTS_DIR="$("$PYTHON_BIN" -c 'import sysconfig; print(sysconfig.get_path("scripts"))')"
[[ -x "$SCRIPTS_DIR/libview" ]] || fail "Installed command not found: $SCRIPTS_DIR/libview"
"$SCRIPTS_DIR/libview" --help >/dev/null
printf '\nInstallation complete.\n'
if [[ "$(command -v libview || true)" == "$SCRIPTS_DIR/libview" ]]; then
    printf 'Start: libview\n'
else
    printf 'Start: "%s/libview"\n' "$SCRIPTS_DIR"
    printf 'Add "%s" to PATH to run libview directly.\n' "$SCRIPTS_DIR"
fi
printf 'Browser: http://127.0.0.1:8765\n'
printf 'Remote: http://SERVER_IP:8765 (listening on all IPv4 interfaces by default)\n'
