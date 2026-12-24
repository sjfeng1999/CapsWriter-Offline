#!/usr/bin/env bash
# 创建本机自签名代码签名证书 "CapsWriter Local Dev" 并导入登录钥匙串。
# 用途：让 CapsWriter.app 拥有稳定的 Designated Requirement，后续重编译启动器也不再丢失 macOS TCC 权限。
set -euo pipefail

CERT_NAME="${1:-CapsWriter Local Dev}"

if security find-identity -v -p codesigning 2>/dev/null | grep -Fq "\"$CERT_NAME\""; then
    echo "✓ 钥匙串中已存在代码签名证书 \"$CERT_NAME\"，无需重复创建。"
    exit 0
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

cat > "$TMP_DIR/cert.cnf" <<EOF
[ req ]
default_bits       = 2048
distinguished_name = dn
x509_extensions    = v3_code_sign
prompt             = no

[ dn ]
CN = $CERT_NAME

[ v3_code_sign ]
basicConstraints       = critical, CA:false
keyUsage               = critical, digitalSignature
extendedKeyUsage       = critical, codeSigning
subjectKeyIdentifier   = hash
EOF

echo "==> 生成本地自签名代码签名证书 \"$CERT_NAME\""
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$TMP_DIR/key.pem" \
    -out "$TMP_DIR/cert.pem" \
    -days 3650 \
    -config "$TMP_DIR/cert.cnf" >/dev/null 2>&1

openssl pkcs12 -export \
    -inkey "$TMP_DIR/key.pem" \
    -in "$TMP_DIR/cert.pem" \
    -out "$TMP_DIR/cert.p12" \
    -passout pass:capswriter >/dev/null 2>&1

KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"
security import "$TMP_DIR/cert.p12" -k "$KEYCHAIN" -P capswriter -T /usr/bin/codesign
security add-trusted-cert -d -r trustRoot -p codeSign -k "$KEYCHAIN" "$TMP_DIR/cert.pem"

echo "✓ 证书 \"$CERT_NAME\" 已安装到登录钥匙串并设为代码签名受信任。"
echo "  接下来运行 bash macos/build_launcher.sh --force 即可使用稳定证书重签 CapsWriter.app。"
