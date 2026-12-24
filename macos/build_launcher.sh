#!/usr/bin/env bash
# 编译 macos/launcher_embed.c 并生成 CapsWriter.app
# 工程特性：
#   1. 基于源码/Python/签名身份的 SHA-256 指纹判定：未变化且签名有效时跳过重编重签，避免每次 setup 弄丢 TCC 权限；
#   2. 若钥匙串存在稳定本地代码签名证书 "CapsWriter Local Dev"（或通过 CAPSWRITER_SIGN_IDENTITY 指定），
#      自动使用稳定 Designated Requirement 签名，跨重建不掉辅助功能/输入监控授权；否则回退 ad-hoc。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT_DIR/.venv/bin/python"
FORCE=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --force)
            FORCE=1
            shift
            ;;
        -h|--help)
            echo "用法: bash macos/build_launcher.sh [--force]"
            exit 0
            ;;
        *)
            echo "未知参数: $1" >&2
            exit 1
            ;;
    esac
done

if [[ ! -x "$PY" ]]; then
    echo "错误：未找到 $PY，请先运行 bash setup-macos.sh" >&2
    exit 1
fi

read -r PY_VER PY_BASE PY_INC PY_LIBSRC < <("$PY" -c '
import os, sys, sysconfig
ver = f"{sys.version_info.major}.{sys.version_info.minor}"
base = sys.base_prefix
inc = sysconfig.get_path("include")
libdir = sysconfig.get_config_var("LIBDIR") or ""
ldlib = sysconfig.get_config_var("LDLIBRARY") or ""
fwprefix = sysconfig.get_config_var("PYTHONFRAMEWORKPREFIX") or ""
candidates = [
    os.path.join(libdir, f"libpython{ver}.dylib"),
    os.path.join(libdir, ldlib) if ldlib else "",
    os.path.join(fwprefix, ldlib) if fwprefix and ldlib else "",
    os.path.join(base, "lib", f"libpython{ver}.dylib"),
]
libsrc = next((os.path.realpath(c) for c in candidates if c and os.path.isfile(c)), "")
if not libsrc:
    raise SystemExit(f"未找到 libpython 动态库，已尝试: {candidates}")
print(ver, base, inc, libsrc)
')

# 自动选择稳定签名证书（若存在）或回退 ad-hoc
SIGN_IDENTITY="${CAPSWRITER_SIGN_IDENTITY:-}"
if [[ -z "$SIGN_IDENTITY" ]]; then
    if security find-identity -v -p codesigning 2>/dev/null | grep -Fq '"CapsWriter Local Dev"'; then
        SIGN_IDENTITY="CapsWriter Local Dev"
    else
        SIGN_IDENTITY="-"
    fi
fi

VENV_LIBDIR="$ROOT_DIR/.venv/lib"
VENV_LIBPY="$VENV_LIBDIR/libpython${PY_VER}.dylib"
mkdir -p "$VENV_LIBDIR"
if [[ -e "$VENV_LIBPY" && ! -L "$VENV_LIBPY" ]]; then
    echo "错误：$VENV_LIBPY 已存在且不是符号链接，停止构建。" >&2
    exit 1
fi
ln -sfn "$PY_LIBSRC" "$VENV_LIBPY"
printf '%s\n' "$PY_BASE" > "$ROOT_DIR/.venv/capswriter-python-prefix"

APP_DIR="$ROOT_DIR/CapsWriter.app"
OUT="$APP_DIR/Contents/MacOS/CapsWriter"
FP_FILE="$ROOT_DIR/.venv/capswriter-app-fingerprint"

CURRENT_FP="$("$PY" - "$ROOT_DIR" "$PY_VER" "$PY_BASE" "$PY_LIBSRC" "$SIGN_IDENTITY" <<'PYEOF'
import hashlib, sys
from pathlib import Path

root = Path(sys.argv[1])
h = hashlib.sha256()
for part in sys.argv[2:]:
    h.update(part.encode("utf-8"))
    h.update(b"\0")
for rel in ("macos/launcher_embed.c", "macos/Info.plist", "macos/build_launcher.sh", "assets/icon.ico"):
    p = root / rel
    h.update(rel.encode("utf-8"))
    h.update(p.read_bytes() if p.is_file() else b"MISSING")
print(h.hexdigest())
PYEOF
)"

if [[ "$FORCE" -eq 0 && -x "$OUT" && -f "$FP_FILE" ]]; then
    SAVED_FP="$(cat "$FP_FILE" 2>/dev/null || true)"
    if [[ "$SAVED_FP" == "$CURRENT_FP" ]] && codesign --verify --deep --strict "$APP_DIR" >/dev/null 2>&1; then
        echo "✓ CapsWriter.app 指纹未变化且签名有效，跳过重编重签（保留现有系统权限）"
        exit 0
    fi
fi

MACOS_DIR="$APP_DIR/Contents/MacOS"
RES_DIR="$APP_DIR/Contents/Resources"
mkdir -p "$MACOS_DIR" "$RES_DIR"
cp "$ROOT_DIR/macos/Info.plist" "$APP_DIR/Contents/Info.plist"

SDK_PATH="$(xcrun --show-sdk-path)"

echo "==> 编译 CapsWriter.app 启动器 (Python $PY_VER, 签名: $SIGN_IDENTITY)"
clang -std=c11 -Wall -Wextra -Werror -O2 -arch arm64 \
    -isysroot "$SDK_PATH" \
    -I"$PY_INC" \
    -DCW_PY_VERSION="\"$PY_VER\"" \
    "$ROOT_DIR/macos/launcher_embed.c" \
    -L"$VENV_LIBDIR" \
    -l"python${PY_VER}" \
    -Wl,-rpath,"@executable_path/../../../.venv/lib" \
    -o "$OUT"

OLD_ID="$(otool -D "$PY_LIBSRC" | tail -n 1)"
if [[ -n "$OLD_ID" && "$OLD_ID" != "@rpath/libpython${PY_VER}.dylib" ]]; then
    install_name_tool -change "$OLD_ID" "@rpath/libpython${PY_VER}.dylib" "$OUT"
fi

if [[ -f "$ROOT_DIR/assets/icon.ico" ]]; then
    ICONSET="$(mktemp -d)/app-icon.iconset"
    mkdir -p "$ICONSET"
    "$PY" - "$ROOT_DIR/assets/icon.ico" "$ICONSET" <<'PYEOF'
import os, sys
from PIL import Image

src, out_dir = sys.argv[1], sys.argv[2]
im = Image.open(src).convert("RGBA")
for size in (16, 32, 128, 256, 512):
    im.resize((size, size), Image.Resampling.LANCZOS).save(os.path.join(out_dir, f"icon_{size}x{size}.png"))
    im.resize((size * 2, size * 2), Image.Resampling.LANCZOS).save(os.path.join(out_dir, f"icon_{size}x{size}@2x.png"))
PYEOF
    iconutil -c icns "$ICONSET" -o "$RES_DIR/app-icon.icns"
    rm -rf "$(dirname "$ICONSET")"
fi

ENTITLEMENTS="$APP_DIR/Contents/entitlements.plist"
cat > "$ENTITLEMENTS" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>com.apple.security.cs.disable-library-validation</key>
    <true/>
    <key>com.apple.security.device.audio-input</key>
    <true/>
</dict>
</plist>
PLIST

codesign --force --deep --options runtime --sign "$SIGN_IDENTITY" --entitlements "$ENTITLEMENTS" "$APP_DIR"
codesign --verify --deep --strict "$APP_DIR"

if strings "$OUT" | grep -q '/Users/'; then
    echo "警告：启动器 Mach-O 中仍包含 /Users/ 路径" >&2
    exit 1
fi

printf '%s\n' "$CURRENT_FP" > "$FP_FILE"
echo "✓ CapsWriter.app 构建并签名完成：$APP_DIR (identity: $SIGN_IDENTITY)"
