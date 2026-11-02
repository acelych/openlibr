#!/usr/bin/env bash
# Public installation manager; use an existing Python environment.
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="${PYTHON:-}"
ARGS=("$@")
while (($#)); do
    case "$1" in
        --python)
            if (($# < 2)) || [[ -z "$2" || "$2" == --* ]]; then
                printf 'Error: --python requires an interpreter path\n' >&2
                exit 2
            fi
            PYTHON_BIN="$2"; shift 2 ;;
        --python=*)
            value="${1#--python=}"
            if [[ -z "$value" || "$value" == --* ]]; then
                printf 'Error: --python requires an interpreter path\n' >&2
                exit 2
            fi
            PYTHON_BIN="$value"; shift ;;
        *) shift ;;
    esac
done
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python >/dev/null 2>&1; then PYTHON_BIN=python;
    elif command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3;
    else printf 'Error: Python 3.11+ is required\n' >&2; exit 1; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || { printf 'Error: Python not found: %s\n' "$PYTHON_BIN" >&2; exit 1; }
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
    printf 'Error: Python 3.11+ is required\n' >&2; exit 1;
}
export PYTHON="$PYTHON_BIN"
exec "$PYTHON_BIN" "$SCRIPT_DIR/setup.py" "${ARGS[@]}"
