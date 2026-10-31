#!/usr/bin/env bash
# Install OpenLibr into the selected existing Python environment.
set -Eeuo pipefail
trap 'printf "OpenLibr 安装失败（第 %s 行），请检查上方错误。\n" "$LINENO" >&2' ERR

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="${PYTHON:-}"
CHECK_ONLY=false
usage() {
    printf '%s\n' '用法：./install.sh [--check] [--python /path/to/python]' \
        '  --check   只检查环境，不安装、不创建配置或修改 shell' \
        '  --python  选择已有 Python 环境，默认当前 python / python3'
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
    else fail '需要 Python 3.11+'; fi
fi
command -v "$PYTHON_BIN" >/dev/null 2>&1 || fail "找不到 Python：$PYTHON_BIN"
"$PYTHON_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || fail '需要 Python 3.11+'
"$PYTHON_BIN" -m pip --version || fail '所选 Python 环境没有可用的 pip'
command -v git >/dev/null 2>&1 || fail '需要 Git 来维护知识库版本'
git --version
[[ -f "$ROOT_DIR/pyproject.toml" && -f "$ROOT_DIR/openlibr/config.py" ]] || fail '缺少 OpenLibr 源码'
"$PYTHON_BIN" - <<'PY'
import shutil
import subprocess
import sys
print("Python：" + sys.executable)
print("共用环境：" + sys.prefix)
for name, expected in (("opencode", "1.19.4"), ("bwrap", None)):
    executable = shutil.which(name)
    if executable is None:
        print(f"Agent 环境未就绪：未找到 {name}；不影响安装和确定性 CLI")
        continue
    try:
        probe = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=10)
        version = probe.stdout.strip()
        if probe.returncode or (expected is not None and version != expected):
            print(f"Agent 环境未就绪：{name} 版本检查未通过" + (f"（需要 {expected}）" if expected else ""))
        else:
            print(f"{name}：{version}")
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        print(f"Agent 环境未就绪：无法完成 {name} 版本检查")
PY
if [[ "$CHECK_ONLY" == true ]]; then
    printf '安装前检查完成；未安装、创建配置或修改 shell。\n'
    exit 0
fi

printf '\n[1/2] 安装 OpenLibr 到当前 Python 环境\n'
"$PYTHON_BIN" -m pip install -e "$ROOT_DIR"
printf '\n[2/2] 初始化配置并检查命令入口\n'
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
existed = config_path.exists()
config = Config.load(config_path)
print(("保留已有配置：" if existed else "已创建默认配置：") + str(config.configFile))
entry = Path(sysconfig.get_path("scripts")) / "openlibr"
if not entry.is_file() or not os.access(entry, os.X_OK):
    raise SystemExit(f"找不到安装后的命令：{entry}")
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
    print("当前 shell 的 PATH 已能找到安装后的 openlibr。")
else:
    local_bin = home / ".local/bin"
    launcher = local_bin / "openlibr"
    marker = "#!/bin/sh\n# OpenLibr installer launcher\n"
    if launcher.exists() or launcher.is_symlink():
        if launcher.is_symlink() or not launcher.is_file() or not launcher.read_text(encoding="utf-8").startswith(marker):
            raise SystemExit(f"命令位置已有其他文件，不覆盖：{launcher}")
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
                raise SystemExit(f"已有不同的 OpenLibr PATH 设置，请检查：{rc}")
            mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
            publish(target, text + ("\n" if text and not text.endswith("\n") else "") + "\n" + block, mode)
        print(f"已接入 shell：{rc}；请打开新终端，或在当前终端执行：")
        print("  . " + shlex.quote(str(rc)))
    else:
        print(f"已生成入口 {launcher}；当前 shell {shell} 的 PATH 请按其语法加入 {local_bin}。")
    print("也可直接执行：" + shlex.quote(str(launcher)))

settings = config.getHarnessSettings("opencode")
if config.getExecutionEnvironment().get("mode") == "sandbox" and settings.get("model") is None and config.getPath("opencodeConfig") is None:
    print("Agent 配置待补充：沙箱需要显式 model 或 paths.opencodeConfig；网关和认证仍由 OpenCode 管理。")
print("安装完成。查看配置：openlibr config；查看用法：openlibr --help")
PY
