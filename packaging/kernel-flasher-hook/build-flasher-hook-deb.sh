#!/usr/bin/env bash
set -euo pipefail

# Build pipa-kernel-flasher-hook_1.4-3_all.deb

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-$(pwd)}"
mkdir -p "$OUT_DIR"
OUT_DIR="$(readlink -f "$OUT_DIR")"

PKG_NAME="pipa-kernel-flasher-hook"
PKG_VER="1.4-3"
PKG_ARCH="all"

STAGE="$(mktemp -d /tmp/pipa-flasher-hook.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT
chmod 0755 "$STAGE"

mkdir -p "${STAGE}/DEBIAN" \
         "${STAGE}/etc/kernel/postinst.d" \
         "${STAGE}/etc/initramfs/post-update.d" \
         "${STAGE}/usr/share/initramfs-tools/hooks" \
         "${STAGE}/usr/share/pipa-kernel-flasher-hook"

install -m 0755 "${SCRIPT_DIR}/zz-pipa-android-boot" "${STAGE}/etc/kernel/postinst.d/zz-pipa-android-boot"
ln -sf "../../kernel/postinst.d/zz-pipa-android-boot" "${STAGE}/etc/initramfs/post-update.d/zz-pipa-android-boot"
install -m 0755 "${SCRIPT_DIR}/pipa-initramfs-hook" "${STAGE}/usr/share/initramfs-tools/hooks/pipa-nvtfw"
install -m 0644 "${SCRIPT_DIR}/pipa-modules" "${STAGE}/usr/share/pipa-kernel-flasher-hook/pipa-modules"

cat > "${STAGE}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${PKG_VER}
Architecture: ${PKG_ARCH}
Section: admin
Priority: optional
Depends: initramfs-tools, mkbootimg, qbootctl, kmod, zstd
Maintainer: Pipa Ubuntu <noreply@pipa.linux>
Description: Slot-safe kernel flasher hook for the Xiaomi Pad 6 (pipa)
 Slot-safe kernel and initramfs post-update hook that builds and flashes
 the Android boot image for the active slot on Xiaomi Pad 6 (pipa),
 guarding against overwriting Android boot_a in dual-boot layouts and
 bundling Novatek panel firmware into the initramfs.
EOF
chmod 0644 "${STAGE}/DEBIAN/control"

cat > "${STAGE}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

case "${1:-}" in
    configure)
        ;;
    *)
        exit 0
        ;;
esac

# Merge pipa-modules into /etc/initramfs-tools/modules without overwriting
# the conffile owned by initramfs-tools-core.
SRC_MODS="/usr/share/pipa-kernel-flasher-hook/pipa-modules"
DST_MODS="/etc/initramfs-tools/modules"
if [ -f "$SRC_MODS" ]; then
    mkdir -p /etc/initramfs-tools
    touch "$DST_MODS"
    while IFS= read -r mod || [ -n "$mod" ]; do
        mod="$(printf '%s' "$mod" | sed 's/#.*//; s/^[[:space:]]*//; s/[[:space:]]*$//')"
        [ -n "$mod" ] || continue
        if ! grep -qxE "[[:space:]]*${mod}([[:space:]]*#.*)?[[:space:]]*" "$DST_MODS" 2>/dev/null; then
            printf '%s\n' "$mod" >> "$DST_MODS"
        fi
    done < "$SRC_MODS"
fi

# If a kernel was installed before this hook package, build missing boot images now.
for vmlinuz in /boot/vmlinuz-*; do
    [ -e "$vmlinuz" ] || continue
    kver="${vmlinuz#/boot/vmlinuz-}"
    if [ ! -s "/boot/initrd.img-${kver}" ] && command -v update-initramfs >/dev/null 2>&1; then
        update-initramfs -c -k "$kver" || true
    fi
    if [ -s "/boot/initrd.img-${kver}" ] && [ ! -s "/boot/boot-${kver}.img" ]; then
        /etc/kernel/postinst.d/zz-pipa-android-boot "$kver" "$vmlinuz" || true
    fi
done

exit 0
EOF
chmod 0755 "${STAGE}/DEBIAN/postinst"

DEB_OUT="${OUT_DIR}/${PKG_NAME}_${PKG_VER}_${PKG_ARCH}.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$DEB_OUT"
echo "[OK] Built ${DEB_OUT}"
