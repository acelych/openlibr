#!/usr/bin/env bash
# Remove LibView and its frontend build artifacts; shared dependencies stay.
set -Eeuo pipefail
trap 'printf "Uninstallation failed at line %s; see the error above.\n" "$LINENO" >&2' ERR

LIBVIEW_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../libview" && pwd -P)"
CHECK_ONLY=false
PYTHON_BIN="${PYTHON:-}"

usage() {
    printf '%s\n' \
        'Usage: scripts/setup.sh --component libview --action uninstall [--check] [--python PATH]' \
        '  --check   Show scope without uninstalling' \
        '  --python  Select the Python environment used for installation'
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
    else fail 'Select the Python interpreter used for installation'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "Python not found: $PYTHON_BIN"
"$PYTHON_BIN" -m pip --version || fail 'pip is unavailable in the selected environment'
"$PYTHON_BIN" -c 'import sys; print("Python: " + sys.executable); print("Shared environment: " + sys.prefix)'

printf 'Scope: libview in the selected Python environment and these generated directories:\n'
TARGETS=(
    "$LIBVIEW_DIR/frontend/node_modules"
    "$LIBVIEW_DIR/frontend/dist"
    "$LIBVIEW_DIR/frontend/coverage"
    "$LIBVIEW_DIR/frontend/.vite"
    "$LIBVIEW_DIR/backend/libview.egg-info"
)
printf '  %s\n' "${TARGETS[@]}"
if [[ "$CHECK_ONLY" == true ]]; then
    printf 'Checks complete; no packages or files removed.\n'
    exit 0
fi

if "$PYTHON_BIN" -m pip show libview >/dev/null 2>&1; then
    "$PYTHON_BIN" -m pip uninstall -y libview
else
    printf 'LibView is not installed; cleaning leftover build artifacts.\n'
fi
rm -rf -- "${TARGETS[@]}"
printf 'Uninstallation complete. OpenLibr, shared dependencies, source and user knowledge preserved.\n'
