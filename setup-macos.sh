#!/usr/bin/env bash
# Apple Silicon macOS 一键完整配置脚本：
# 执行完成后，直接点击 /Applications/CapsWriter.app（或仓库根目录的 CapsWriter.app）
# 即可自动启动本地服务端 + 菜单栏客户端，长按 Fn 说话、松开上屏。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
LLAMA_VERSION="b10621"
LLAMA_SHA256="429c8270608600188035e5e92f7d78dffb7900904fe7dd7e6a84f48068cd13cf"
LLAMA_ASSET="llama-${LLAMA_VERSION}-bin-macos-arm64.tar.gz"
LLAMA_URL="https://github.com/ggml-org/llama.cpp/releases/download/${LLAMA_VERSION}/${LLAMA_ASSET}"
BIN_DIR="$ROOT_DIR/core/server/engines/llama/bin"

SKIP_MODELS=0
LINK_APPLICATIONS=1
ENABLE_AUTOSTART=0
FORCE_REBUILD_APP=0
MODEL_ROLE="all"
MODEL_SOURCE="auto"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-models)
            SKIP_MODELS=1
            shift
            ;;
        --no-applications-link)
            LINK_APPLICATIONS=0
            shift
            ;;
        --autostart)
            ENABLE_AUTOSTART=1
            shift
            ;;
        --force-rebuild-app)
            FORCE_REBUILD_APP=1
            shift
            ;;
        --source)
            MODEL_SOURCE="${2:?缺少 --source 参数值}"
            shift 2
            ;;
        all|asr|correction)
            MODEL_ROLE="$1"
            shift
            ;;
        -h|--help)
            echo "用法: bash setup-macos.sh [all|asr|correction] [--source auto|modelscope|huggingface|github] [--skip-models] [--autostart] [--force-rebuild-app] [--no-applications-link]"
            exit 0
            ;;
        *)
            echo "未知参数: $1" >&2
            exit 1
            ;;
    esac
done

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
    echo "错误：setup-macos.sh 仅支持 Apple Silicon (arm64) macOS。" >&2
    exit 1
fi

for cmd in uv clang curl tar codesign shasum; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "错误：未找到必需工具 $cmd。请先安装（例如 brew install uv 或 xcode-select --install）。" >&2
        exit 1
    fi
done

echo "==> [1/6] 同步 Python 虚拟环境 (.venv)"
cd "$ROOT_DIR"
uv sync --no-dev
PY="$ROOT_DIR/.venv/bin/python"

echo "==> [2/6] 安装并校验 llama.cpp ${LLAMA_VERSION} (macOS arm64 Metal) 运行库"
mkdir -p "$BIN_DIR"
ARCHIVE="$ROOT_DIR/.venv/$LLAMA_ASSET"
if [[ ! -f "$ARCHIVE" ]] || ! echo "$LLAMA_SHA256  $ARCHIVE" | shasum -a 256 -c - >/dev/null; then
    echo "    下载 $LLAMA_URL"
    curl -fL --retry 3 -o "$ARCHIVE" "$LLAMA_URL"
    echo "$LLAMA_SHA256  $ARCHIVE" | shasum -a 256 -c -
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
mkdir -p "$TMP_DIR/extract"
tar -xzf "$ARCHIVE" -C "$TMP_DIR/extract"

FOUND=0
while IFS= read -r -d '' f; do
    if [[ -f "$f" && ! -L "$f" && "$f" == *.dylib ]]; then
        xattr -d com.apple.quarantine "$f" 2>/dev/null || true
        codesign --force --sign - "$f"
    fi
    cp -af "$f" "$BIN_DIR/"
    FOUND=$((FOUND + 1))
done < <(find "$TMP_DIR/extract" \( -name "*.dylib" -o -name "*.metal" \) -print0)

if [[ "$FOUND" -eq 0 ]]; then
    echo "错误：未在 ${LLAMA_ASSET} 中找到 .dylib 文件。" >&2
    exit 1
fi
echo "    已安装 $FOUND 个动态库/着色器条目到 $BIN_DIR"

"$PY" - <<'PYEOF'
import ctypes
from core.server.engines.llama import llama

cp = llama.llama_context_default_params()
assert cp.n_ctx > 0 and cp.n_batch > 0, f"ABI 结构体错位: n_ctx={cp.n_ctx}, n_batch={cp.n_batch}"

g = llama.ggml
g.ggml_backend_dev_count.restype = ctypes.c_size_t
g.ggml_backend_dev_get.argtypes = [ctypes.c_size_t]
g.ggml_backend_dev_get.restype = ctypes.c_void_p
g.ggml_backend_dev_name.argtypes = [ctypes.c_void_p]
g.ggml_backend_dev_name.restype = ctypes.c_char_p
g.ggml_backend_dev_description.argtypes = [ctypes.c_void_p]
g.ggml_backend_dev_description.restype = ctypes.c_char_p
devs = [
    f"{g.ggml_backend_dev_name(g.ggml_backend_dev_get(i)).decode()} ({g.ggml_backend_dev_description(g.ggml_backend_dev_get(i)).decode()})"
    for i in range(g.ggml_backend_dev_count())
]
assert any(d.startswith("MTL") for d in devs), f"未检测到 Metal 设备: {devs}"
print(f"    ✓ llama.cpp ABI 与 Metal 自检通过 ({', '.join(devs)})")
PYEOF

echo "==> [3/6] 检查/构建并签名 CapsWriter.app"
if [[ "$FORCE_REBUILD_APP" -eq 1 ]]; then
    bash "$ROOT_DIR/macos/build_launcher.sh" --force
else
    bash "$ROOT_DIR/macos/build_launcher.sh"
fi

echo "==> [4/6] 安装 CLI 与应用程序入口"
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/capswriter" <<EOF
#!/usr/bin/env bash
exec "$ROOT_DIR/.venv/bin/python" "$ROOT_DIR/macos/capswriter.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/capswriter" "$ROOT_DIR/download-models.sh" "$ROOT_DIR/macos/capswriter.py" "$ROOT_DIR/start_client_macos.py"

if [[ "$LINK_APPLICATIONS" -eq 1 ]]; then
    APP_LINK="/Applications/CapsWriter.app"
    if [[ -L "$APP_LINK" || ! -e "$APP_LINK" ]]; then
        ln -sfn "$ROOT_DIR/CapsWriter.app" "$APP_LINK"
        echo "    ✓ 已创建快捷入口：$APP_LINK -> $ROOT_DIR/CapsWriter.app"
    else
        echo "    ! $APP_LINK 已存在实体应用，保留未覆盖；可直接点击 $ROOT_DIR/CapsWriter.app"
    fi
fi

if [[ "$ENABLE_AUTOSTART" -eq 1 ]]; then
    "$HOME/.local/bin/capswriter" install
fi

if [[ "$SKIP_MODELS" -eq 0 ]]; then
    echo "==> [5/6] 下载并校验 Qwen3 模型（已有完整权重会自动跳过）"
    bash "$ROOT_DIR/download-models.sh" "$MODEL_ROLE" --source "$MODEL_SOURCE"
else
    echo "==> [5/6] 已跳过模型下载（稍后可运行 ./download-models.sh）"
fi

echo "==> [6/6] 环境与端口检查"
PORT="$("$PY" -c 'from config_client import ClientConfig; print(ClientConfig.port)')"
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "    ! 注意：端口 $PORT 当前已被已有进程占用："
    lsof -nP -iTCP:"$PORT" -sTCP:LISTEN | awk 'NR==1 || NR<=4 {print "      " $0}'
    echo "      若为旧版 CapsWriter，请先关闭旧进程再打开新 CapsWriter.app，否则客户端会复用旧服务端。"
fi

"$HOME/.local/bin/capswriter" doctor || true

echo ""
echo "✓ 配置完成！现在直接点击打开："
echo "    $ROOT_DIR/CapsWriter.app"
if [[ -L "/Applications/CapsWriter.app" ]]; then
    echo "  或从「应用程序 / Spotlight」打开：CapsWriter.app"
fi
echo ""
echo "首次点击 CapsWriter.app 后："
echo "  1. App 会自动在后台拉起本地识别服务端并显示顶部菜单栏图标（约 3~4 秒模型加载完成后自动就绪）；"
echo "  2. 在「系统设置 → 隐私与安全性」为 CapsWriter 勾选「辅助功能」「输入监控」「麦克风」；"
echo "  3. 授权完成后点击菜单栏图标 →「重启 CapsWriter」，即可长按 Fn (🌐) 说话、松开自动上屏。"
