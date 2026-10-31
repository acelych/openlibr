#!/usr/bin/env bash
# Remove LibView and its frontend build artifacts; shared dependencies stay.
set -Eeuo pipefail
trap 'printf "卸载失败（第 %s 行），请检查上方错误。\n" "$LINENO" >&2' ERR

LIBVIEW_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
CHECK_ONLY=false
PYTHON_BIN="${PYTHON:-}"

usage() {
    printf '%s\n' \
        '用法：./libview/uninstall.sh [--check] [--python /path/to/python]' \
        '  --check   查看卸载范围并检查 Python/pip，不执行卸载' \
        '  --python  指定安装 LibView 时使用的 Python 环境'
}

fail() { printf '错误：%s\n' "$*" >&2; exit 1; }

while (($#)); do
    case "$1" in
        --check) CHECK_ONLY=true; shift ;;
        --python)
            (($# >= 2)) || fail '--python 缺少解释器路径'
            PYTHON_BIN="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "未知参数：$1" ;;
    esac
done

if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python >/dev/null 2>&1; then PYTHON_BIN=python;
    elif command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3;
    else fail '未找到 Python，请指定安装时使用的解释器'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "未找到 Python：$PYTHON_BIN"
"$PYTHON_BIN" -m pip --version || fail '指定的 Python 环境没有可用的 pip'
"$PYTHON_BIN" -c 'import sys; print("Python：" + sys.executable); print("共用环境：" + sys.prefix)'

printf '卸载范围：当前 Python 环境中的 libview 包，以及以下生成目录：\n'
TARGETS=(
    "$LIBVIEW_DIR/frontend/node_modules"
    "$LIBVIEW_DIR/frontend/dist"
    "$LIBVIEW_DIR/frontend/coverage"
    "$LIBVIEW_DIR/frontend/.vite"
    "$LIBVIEW_DIR/backend/libview.egg-info"
)
printf '  %s\n' "${TARGETS[@]}"
if [[ "$CHECK_ONLY" == true ]]; then
    printf '检查完成；未执行卸载或删除。\n'
    exit 0
fi

if "$PYTHON_BIN" -m pip show libview >/dev/null 2>&1; then
    "$PYTHON_BIN" -m pip uninstall -y libview
else
    printf '当前 Python 环境未安装 LibView，继续清理生成目录。\n'
fi
rm -rf -- "${TARGETS[@]}"
printf '卸载完成。OpenLibr、共享 Python 依赖、源码和用户知识库均保留。\n'
