#!/usr/bin/env bash
set -euo pipefail

# Build pipa-vte-touch_1.0-2_arm64.deb

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-$(pwd)}"
mkdir -p "$OUT_DIR"
OUT_DIR="$(readlink -f "$OUT_DIR")"

PKG_NAME="pipa-vte-touch"
PKG_VER="1.0-2"
PKG_ARCH="arm64"

STAGE="$(mktemp -d /tmp/pipa-vte-touch.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT
chmod 0755 "$STAGE"

mkdir -p "${STAGE}/DEBIAN" \
         "${STAGE}/usr/local/lib" \
         "${STAGE}/usr/bin"

gcc -O2 -shared -fPIC -Wall -Wextra \
    -o "${STAGE}/usr/local/lib/libpipa-vte-touch.so" \
    "${SCRIPT_DIR}/pipa_vte_touch.c"
if command -v strip >/dev/null 2>&1; then
    strip --strip-unneeded "${STAGE}/usr/local/lib/libpipa-vte-touch.so" || true
fi
chmod 0755 "${STAGE}/usr/local/lib/libpipa-vte-touch.so"

cat > "${STAGE}/usr/bin/ptyxis" <<'EOF'
#!/bin/sh
if [ -r /usr/local/lib/libpipa-vte-touch.so ]; then
    export LD_PRELOAD="/usr/local/lib/libpipa-vte-touch.so${LD_PRELOAD:+:$LD_PRELOAD}"
fi
exec /usr/bin/ptyxis.real "$@"
EOF
chmod 0755 "${STAGE}/usr/bin/ptyxis"

cat > "${STAGE}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${PKG_VER}
Architecture: ${PKG_ARCH}
Section: utils
Priority: optional
Depends: libc6
Maintainer: Pipa Ubuntu <noreply@pipa.linux>
Description: GTK4/VTE touchscreen kinetic scroll workaround for Xiaomi Pad 6 (pipa)
 Installs an LD_PRELOAD interposer library and diverts /usr/bin/ptyxis so
 touchscreen swipes scroll VTE terminals instead of being claimed by
 vte-click-gesture (GNOME/vte#2964).
EOF
chmod 0644 "${STAGE}/DEBIAN/control"

cat > "${STAGE}/DEBIAN/preinst" <<'EOF'
#!/bin/sh
set -e

case "${1:-}" in
    install|upgrade)
        if [ -z "$(dpkg-divert --listpackage /usr/bin/ptyxis 2>/dev/null || true)" ]; then
            dpkg-divert --package pipa-vte-touch --add --rename \
                --divert /usr/bin/ptyxis.real /usr/bin/ptyxis
        fi
        ;;
esac

exit 0
EOF
chmod 0755 "${STAGE}/DEBIAN/preinst"

cat > "${STAGE}/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e

case "${1:-}" in
    remove|purge)
        if [ "$(dpkg-divert --listpackage /usr/bin/ptyxis 2>/dev/null || true)" = "pipa-vte-touch" ]; then
            dpkg-divert --package pipa-vte-touch --remove --rename \
                --divert /usr/bin/ptyxis.real /usr/bin/ptyxis
        fi
        ;;
esac

exit 0
EOF
chmod 0755 "${STAGE}/DEBIAN/postrm"

DEB_OUT="${OUT_DIR}/${PKG_NAME}_${PKG_VER}_${PKG_ARCH}.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$DEB_OUT"
echo "[OK] Built ${DEB_OUT}"
