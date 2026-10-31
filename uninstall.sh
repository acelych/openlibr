#!/usr/bin/env bash
# Uninstall the application; never delete OpenLibr configuration or knowledge.
set -Eeuo pipefail
trap 'printf "OpenLibr 卸载失败（第 %s 行），请检查上方错误。\n" "$LINENO" >&2' ERR
PYTHON_BIN="${PYTHON:-}"
CHECK_ONLY=false
usage() {
    printf '%s\n' '用法：./uninstall.sh [--check] [--python /path/to/python]' \
        '  --check   仅检查所选 Python 环境并显示范围，不执行卸载' \
        '  --python  使用安装时选择的 Python 环境'
}
fail() { printf '错误：%s\n' "$*" >&2; exit 1; }
while (($#)); do
    case "$1" in
        --check) CHECK_ONLY=true; shift ;;
        --python) (($# >= 2)) || fail '--python 缺少解释器路径'; PYTHON_BIN="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "未知参数：$1" ;;
    esac
done
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python >/dev/null 2>&1; then PYTHON_BIN=python;
    elif command -v python3 >/dev/null 2>&1; then PYTHON_BIN=python3;
    else fail '请指定安装时使用的 Python 解释器'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "找不到 Python：$PYTHON_BIN"
"$PYTHON_BIN" -m pip --version || fail '所选 Python 环境没有可用的 pip'
printf '卸载范围：所选 Python 环境中的 openlibr 包，以及本安装器生成的用户命令入口。\n'
printf '保留 ~/.config/openlibr、知识库、日志、checkpoint、源码和共享依赖。\n'
if [[ "$CHECK_ONLY" == true ]]; then
    printf '检查完成；未卸载或修改任何文件。\n'
    exit 0
fi
if "$PYTHON_BIN" -m pip show openlibr >/dev/null 2>&1; then
    "$PYTHON_BIN" -m pip uninstall -y openlibr
else
    printf '所选环境未安装 OpenLibr，检查安装器留下的入口。\n'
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
            print("已移除安装器入口：" + str(launcher))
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
        print("已移除安装器 PATH 段：" + str(rc))
else:
    print("用户命令目录仍有其他入口，保留共享 PATH 设置。")
print("OpenLibr 卸载完成，用户配置与知识数据未删除。")
PY
