#!/usr/bin/env bash
# Install into OpenLibr's current Python environment, without creating a venv.
set -Eeuo pipefail
trap 'printf "安装失败（第 %s 行），请检查上方错误。\n" "$LINENO" >&2' ERR

LIBVIEW_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
ROOT_DIR="$(cd -- "$LIBVIEW_DIR/.." && pwd -P)"
CHECK_ONLY=false
PYTHON_BIN="${PYTHON:-}"

usage() {
    printf '%s\n' \
        '用法：./libview/install.sh [--check] [--python /path/to/python]' \
        '  --check   仅检查环境，不安装或构建' \
        '  --python  使用指定的现有 Python 环境（默认当前 python / python3）'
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
    else fail '未找到 Python；需要 Python 3.11+'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "未找到 Python：$PYTHON_BIN"
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
    || fail '需要 Python 3.11+'
"$PYTHON_BIN" -m pip --version || fail '当前 Python 环境没有可用的 pip'
"$PYTHON_BIN" -c 'import sys; print("Python：" + sys.executable); print("共用环境：" + sys.prefix)'

for tool in node npm git; do
    command -v "$tool" >/dev/null 2>&1 || fail "未找到 $tool，请先安装"
done
node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 20 || (major === 20 && minor >= 19) ? 0 : 1)' \
    || fail '需要 Node.js 20.19+（也支持更新的大版本）'
printf 'Node.js：'; node --version
printf 'npm：'; npm --version
git --version

[[ -f "$ROOT_DIR/pyproject.toml" && -f "$ROOT_DIR/openlibr/config.py" ]] \
    || fail '找不到父目录 OpenLibr 源码，请保留 libview 的项目目录结构'
for path in backend/pyproject.toml frontend/package.json frontend/package-lock.json; do
    [[ -f "$LIBVIEW_DIR/$path" ]] || fail "缺少文件：$LIBVIEW_DIR/$path"
done
if [[ "$CHECK_ONLY" == true ]]; then
    printf '环境检查通过；未执行安装或构建。\n'
    exit 0
fi

printf '\n[1/3] 安装 OpenLibr 和 LibView 后端到当前 Python 环境\n'
"$PYTHON_BIN" -m pip install -e "$ROOT_DIR" -e "$LIBVIEW_DIR/backend"
printf '\n[2/3] 安装锁定的前端依赖（包含构建工具）\n'
npm --prefix "$LIBVIEW_DIR/frontend" ci --include=dev
printf '\n[3/3] 构建前端\n'
npm --prefix "$LIBVIEW_DIR/frontend" run build
[[ -f "$LIBVIEW_DIR/frontend/dist/index.html" ]] || fail '构建未产生 dist/index.html'

SCRIPTS_DIR="$("$PYTHON_BIN" -c 'import sysconfig; print(sysconfig.get_path("scripts"))')"
[[ -x "$SCRIPTS_DIR/libview" ]] || fail "未找到安装后的命令：$SCRIPTS_DIR/libview"
"$SCRIPTS_DIR/libview" --help >/dev/null
printf '\n安装完成。\n'
if [[ "$(command -v libview || true)" == "$SCRIPTS_DIR/libview" ]]; then
    printf '启动：libview\n'
else
    printf '启动："%s/libview"\n' "$SCRIPTS_DIR"
    printf '将 "%s" 加入 PATH 后可直接使用 libview。\n' "$SCRIPTS_DIR"
fi
printf '浏览器：http://127.0.0.1:8765\n'
printf '远程访问：http://服务器IP:8765（默认监听所有 IPv4 网卡）\n'
