#!/usr/bin/env bash
# Apple Silicon macOS 一键配置与启动脚本：
# 新环境克隆仓库后直接运行 bash start-macos.sh：
#   - 缺少 .venv / Metal 运行库 / CapsWriter.app 时自动运行 setup-macos.sh；
#   - 缺少模型权重时自动运行 download-models.sh（支持断点续传）；
#   - 就绪后自动启动本地服务端并拉起 CapsWriter.app 菜单栏客户端。
# 也支持管理命令：bash start-macos.sh [start|stop|restart|status|doctor|setup|install|uninstall]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
ACTION="start"
SKIP_MODELS=0
MODEL_ROLE="all"
MODEL_SOURCE="auto"
SETUP_EXTRA=()
CLI_ARGS=()

if [[ $# -gt 0 ]]; then
    case "$1" in
        start|stop|restart|status|doctor|setup|install|uninstall|logs|reset-permissions)
            ACTION="$1"
            shift
            ;;
        -h|--help)
            cat <<'EOF'
用法: bash start-macos.sh [动作] [选项]

动作（默认 start）:
  start              新环境自动安装环境与模型，随后一键启动服务端与 CapsWriter.app
  stop               停止本地服务端与客户端
  restart            重启本地服务端与客户端
  status             查看运行状态
  doctor             检查环境、Metal 库、模型、权限与 Fn 键设置
  setup              仅执行环境配置与模型下载，不启动
  install            注册开机自启 (LaunchAgent)
  uninstall          取消开机自启
  logs [server|client] 查看实时日志

选项:
  --skip-models                  跳过模型下载检查
  --source auto|modelscope|huggingface|github  指定模型下载源
  --server-only / --client-only  仅启动/停止服务端或客户端
  --autostart                    首次安装时同时注册开机自启
EOF
            exit 0
            ;;
    esac
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-models)
            SKIP_MODELS=1
            shift
            ;;
        --source)
            MODEL_SOURCE="${2:?缺少 --source 参数值}"
            shift 2
            ;;
        --autostart|--force-rebuild-app|--no-applications-link)
            SETUP_EXTRA+=("$1")
            shift
            ;;
        all|asr|correction)
            MODEL_ROLE="$1"
            shift
            ;;
        *)
            CLI_ARGS+=("$1")
            shift
            ;;
    esac
done

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
    echo "错误：start-macos.sh 仅支持 Apple Silicon (arm64) macOS。" >&2
    exit 1
fi

PY="$ROOT_DIR/.venv/bin/python"
APP_EXE="$ROOT_DIR/CapsWriter.app/Contents/MacOS/CapsWriter"
BIN_DIR="$ROOT_DIR/core/server/engines/llama/bin"

runtime_ready() {
    [[ -x "$PY" && -f "$BIN_DIR/libllama.dylib" && -f "$BIN_DIR/libggml-metal.dylib" && -x "$APP_EXE" ]]
}

models_ready() {
    "$PY" - "$ROOT_DIR" "$MODEL_ROLE" <<'PYEOF'
import json
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
role = sys.argv[2]
server_cfg = root / "config_server.py"
if server_cfg.is_file():
    m = re.search(r"(?m)^\s*model_type\s*=\s*['\"]([^'\"]+)['\"]", server_cfg.read_text(encoding="utf-8"))
    if m and m.group(1).strip().lower() != "qwen_asr":
        raise SystemExit(0)
manifest = root / "core/tools/weights.json"
if not manifest.is_file():
    raise SystemExit(0)
data = json.loads(manifest.read_text(encoding="utf-8"))
for item in data.get("files", []):
    if role != "all" and item.get("role") != role:
        continue
    path = root / item["path"]
    if not path.is_file() or path.stat().st_size != int(item["size"]):
        raise SystemExit(1)
raise SystemExit(0)
PYEOF
}

build_setup_args() {
    SETUP_ARGS=()
    if [[ "$SKIP_MODELS" -eq 1 ]]; then
        SETUP_ARGS+=(--skip-models)
    else
        SETUP_ARGS+=("$MODEL_ROLE" --source "$MODEL_SOURCE")
    fi
    for arg in "${SETUP_EXTRA[@]+"${SETUP_EXTRA[@]}"}"; do
        SETUP_ARGS+=("$arg")
    done
}

if [[ "$ACTION" == "setup" ]]; then
    build_setup_args
    exec bash "$ROOT_DIR/setup-macos.sh" "${SETUP_ARGS[@]}"
fi

if [[ "$ACTION" == "start" || "$ACTION" == "restart" ]]; then
    if ! runtime_ready; then
        echo "==> 检测到当前环境尚未初始化，先自动执行 setup-macos.sh..."
        build_setup_args
        bash "$ROOT_DIR/setup-macos.sh" "${SETUP_ARGS[@]}"
    elif [[ "$SKIP_MODELS" -eq 0 ]] && ! models_ready; then
        echo "==> 检测到缺少模型权重，自动下载并校验 ($MODEL_ROLE, 源: $MODEL_SOURCE)..."
        bash "$ROOT_DIR/download-models.sh" "$MODEL_ROLE" --source "$MODEL_SOURCE"
    fi
fi

if [[ ! -x "$PY" ]]; then
    echo "错误：虚拟环境尚未安装，请先运行 bash start-macos.sh。" >&2
    exit 1
fi

exec "$PY" "$ROOT_DIR/macos/capswriter.py" "$ACTION" "${CLI_ARGS[@]+"${CLI_ARGS[@]}"}"
