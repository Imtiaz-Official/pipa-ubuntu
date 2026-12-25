#!/usr/bin/env bash
set -euo pipefail

# Build ARM64 Linux kernel .deb packages (linux-image-pipa, linux-headers-pipa)
# and pipa-kernel-flasher-hook .deb natively inside an Ubuntu 26.04 container.
#
# Usage:
#   build-kernel-debs.sh <pkg_dir> <linux_src_dir> <out_dir>

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <pkg_dir> <linux_src_dir> <out_dir>" >&2
    exit 1
fi

PKG_DIR="$(readlink -f "$1")"
LINUX_SRC_DIR="$(readlink -f "$2")"
OUT_DIR="$(mkdir -p "$3" && readlink -f "$3")"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FLASHER_HOOK_SCRIPT="${REPO_ROOT}/packaging/kernel-flasher-hook/build-flasher-hook-deb.sh"

SPEC_FILE="${PKG_DIR}/kernel/kernel.spec"
CONFIG_FILE="${PKG_DIR}/kernel/pipa.config"

if [ ! -f "$SPEC_FILE" ]; then
    echo "ERROR: kernel.spec not found at ${SPEC_FILE}" >&2
    exit 1
fi
if [ ! -f "$CONFIG_FILE" ]; then
    echo "ERROR: pipa.config not found at ${CONFIG_FILE}" >&2
    exit 1
fi
if [ ! -d "$LINUX_SRC_DIR" ] || [ ! -f "${LINUX_SRC_DIR}/Makefile" ]; then
    echo "ERROR: valid Linux source tree not found at ${LINUX_SRC_DIR}" >&2
    exit 1
fi

# Install build dependencies when running as root (standard in CI container)
if [ "$(id -u)" -eq 0 ] && [ "${SKIP_APT:-0}" != "1" ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    BUILD_DEPS=(
        build-essential
        bc
        bison
        flex
        libssl-dev
        libelf-dev
        zstd
        rsync
        kmod
        cpio
        git
        python3
        dpkg-dev
        patch
        xz-utils
        ca-certificates
    )
    if apt-cache show pahole >/dev/null 2>&1; then
        BUILD_DEPS+=(pahole)
    elif apt-cache show dwarves >/dev/null 2>&1; then
        BUILD_DEPS+=(dwarves)
    fi
    apt-get install -y --no-install-recommends "${BUILD_DEPS[@]}"
fi

# Parse Version, numeric Release, and ordered Patch<N>: entries from kernel.spec
KVER_BASE="$(sed -nE 's/^Version:[[:space:]]*([^[:space:]]+).*/\1/p' "$SPEC_FILE" | head -n 1 | tr -d '\r')"
KREL="$(sed -nE 's/^Release:[[:space:]]*([0-9]+).*/\1/p' "$SPEC_FILE" | head -n 1 | tr -d '\r')"

if [ -z "$KVER_BASE" ] || [ -z "$KREL" ]; then
    echo "ERROR: failed to parse Version ('${KVER_BASE}') or Release ('${KREL}') from ${SPEC_FILE}" >&2
    exit 1
fi

PKG_VERSION="${KVER_BASE}-${KREL}"
LOCALVER="-${KREL}-pipa"

echo "[*] Parsed kernel.spec: Version=${KVER_BASE}, Release=${KREL}, LocalVersion=${LOCALVER}"

cd "$LINUX_SRC_DIR"

# Apply all Patch<N>: entries from kernel.spec in numerical order
while IFS=' ' read -r patch_num patch_name; do
    [ -n "$patch_name" ] || continue
    patch_path="${PKG_DIR}/kernel/${patch_name}"
    if [ ! -f "$patch_path" ]; then
        echo "ERROR: Patch${patch_num} not found at ${patch_path}" >&2
        exit 1
    fi
    if patch -p1 -R --dry-run --silent < "$patch_path" >/dev/null 2>&1; then
        echo "[*] Patch${patch_num} (${patch_name}) already applied, skipping"
    else
        echo "[*] Applying Patch${patch_num}: ${patch_name}"
        patch -p1 --batch --no-backup-if-mismatch < "$patch_path"
    fi
done < <(sed -nE 's/^Patch([0-9]+):[[:space:]]*([^[:space:]]+).*/\1 \2/p' "$SPEC_FILE" | tr -d '\r' | sort -n -k1,1)

# Prevent scripts/setlocalversion from appending '+' or '-dirty'
touch "${LINUX_SRC_DIR}/.scmversion"

# Configure kernel from pipa.config + Ubuntu 26.04 AppArmor / SquashFS ZSTD support
cp -f "$CONFIG_FILE" .config
./scripts/config \
    --enable SECURITY_APPARMOR \
    --disable DEFAULT_SECURITY_DAC \
    --enable DEFAULT_SECURITY_APPARMOR \
    --set-str LSM "landlock,lockdown,yama,loadpin,safesetid,integrity,apparmor,bpf" \
    --enable SQUASHFS_ZSTD

make LOCALVERSION="${LOCALVER}" olddefconfig

if ! grep -q '^CONFIG_SECURITY_APPARMOR=y' .config; then
    echo "ERROR: CONFIG_SECURITY_APPARMOR=y was not retained after olddefconfig" >&2
    exit 1
fi
if ! grep -q '^CONFIG_SQUASHFS_ZSTD=y' .config; then
    echo "ERROR: CONFIG_SQUASHFS_ZSTD=y was not retained after olddefconfig" >&2
    exit 1
fi

NPROC="$(nproc)"
echo "[*] Building Image.gz, modules, and dtbs with -j${NPROC}..."
make LOCALVERSION="${LOCALVER}" -j"${NPROC}" Image.gz modules dtbs

KVER="$(make LOCALVERSION="${LOCALVER}" -s kernelrelease)"
if [ -z "$KVER" ]; then
    echo "ERROR: failed to determine kernelrelease" >&2
    exit 1
fi
echo "[*] Built kernel release: ${KVER}"

DTB_SRC="arch/arm64/boot/dts/qcom/sm8250-xiaomi-pipa.dtb"
if [ ! -f "$DTB_SRC" ]; then
    echo "ERROR: expected DTB not found at ${DTB_SRC}" >&2
    exit 1
fi

WORK_DIR="$(mktemp -d /tmp/pipa-kernel-deb.XXXXXX)"
trap 'rm -rf "$WORK_DIR"' EXIT

# ---------------------------------------------------------------------------
# Package 1: linux-image-pipa_<ver>-<rel>_arm64.deb
# ---------------------------------------------------------------------------
IMG_STAGE="${WORK_DIR}/linux-image-pipa"
mkdir -p "${IMG_STAGE}/DEBIAN" \
         "${IMG_STAGE}/boot" \
         "${IMG_STAGE}/usr/lib/modules/${KVER}" \
         "${IMG_STAGE}/usr/lib/firmware/pipa"
chmod 0755 "$IMG_STAGE"

install -m 0644 arch/arm64/boot/Image.gz "${IMG_STAGE}/boot/vmlinuz-${KVER}"
install -m 0644 System.map "${IMG_STAGE}/boot/System.map-${KVER}"
install -m 0644 .config "${IMG_STAGE}/boot/config-${KVER}"

make LOCALVERSION="${LOCALVER}" modules_install INSTALL_MOD_PATH="${IMG_STAGE}/usr" DEPMOD=true
rm -f "${IMG_STAGE}/usr/lib/modules/${KVER}/build" "${IMG_STAGE}/usr/lib/modules/${KVER}/source"

install -m 0644 "$DTB_SRC" "${IMG_STAGE}/usr/lib/modules/${KVER}/devicetree"
ln -sf ./devicetree "${IMG_STAGE}/usr/lib/modules/${KVER}/dtb"
install -m 0644 "$DTB_SRC" "${IMG_STAGE}/usr/lib/firmware/pipa/sm8250-xiaomi-pipa.dtb"

cat > "${IMG_STAGE}/DEBIAN/control" <<EOF
Package: linux-image-pipa
Version: ${PKG_VERSION}
Architecture: arm64
Section: kernel
Priority: optional
Provides: linux-image
Depends: initramfs-tools, kmod
Maintainer: Pipa Ubuntu <noreply@pipa.linux>
Description: Mainline Linux kernel image and modules for Xiaomi Pad 6 (pipa)
 Mainline Linux ${KVER} kernel image, modules, and device tree blob
 configured for Xiaomi Pad 6 (pipa / sm8250).
EOF
chmod 0644 "${IMG_STAGE}/DEBIAN/control"

cat > "${IMG_STAGE}/DEBIAN/postinst" <<EOF
#!/bin/sh
set -e

case "\${1:-}" in
    configure)
        ;;
    *)
        exit 0
        ;;
esac

kver="${KVER}"

depmod -a "\${kver}"

export INITRD=Yes
export DEB_MAINT_PARAMS="configure \${2:-}"
if [ -d /etc/kernel/postinst.d ]; then
    run-parts --arg="\${kver}" --arg="/boot/vmlinuz-\${kver}" /etc/kernel/postinst.d || true
fi

if [ ! -e "/boot/initrd.img-\${kver}" ] && command -v update-initramfs >/dev/null 2>&1; then
    update-initramfs -c -k "\${kver}" || true
    if [ -x /etc/kernel/postinst.d/zz-pipa-android-boot ] && [ ! -e /etc/initramfs/post-update.d/zz-pipa-android-boot ]; then
        /etc/kernel/postinst.d/zz-pipa-android-boot "\${kver}" "/boot/vmlinuz-\${kver}" || true
    fi
fi

exit 0
EOF
chmod 0755 "${IMG_STAGE}/DEBIAN/postinst"

cat > "${IMG_STAGE}/DEBIAN/prerm" <<EOF
#!/bin/sh
set -e

kver="${KVER}"

case "\${1:-}" in
    remove|purge)
        if [ -d /etc/kernel/prerm.d ]; then
            run-parts --arg="\${kver}" --arg="/boot/vmlinuz-\${kver}" /etc/kernel/prerm.d || true
        fi
        ;;
esac

exit 0
EOF
chmod 0755 "${IMG_STAGE}/DEBIAN/prerm"

cat > "${IMG_STAGE}/DEBIAN/postrm" <<EOF
#!/bin/sh
set -e

kver="${KVER}"

case "\${1:-}" in
    remove|purge)
        rm -f "/boot/initrd.img-\${kver}" "/boot/boot-\${kver}.img" || true
        if [ -d /etc/kernel/postrm.d ]; then
            run-parts --arg="\${kver}" --arg="/boot/vmlinuz-\${kver}" /etc/kernel/postrm.d || true
        fi
        ;;
esac

exit 0
EOF
chmod 0755 "${IMG_STAGE}/DEBIAN/postrm"

IMG_DEB="${OUT_DIR}/linux-image-pipa_${PKG_VERSION}_arm64.deb"
dpkg-deb --build --root-owner-group "$IMG_STAGE" "$IMG_DEB"
echo "[OK] Built ${IMG_DEB}"

# ---------------------------------------------------------------------------
# Package 2: linux-headers-pipa_<ver>-<rel>_arm64.deb
# ---------------------------------------------------------------------------
HDR_STAGE="${WORK_DIR}/linux-headers-pipa"
mkdir -p "${HDR_STAGE}/DEBIAN" "${HDR_STAGE}/usr/src/linux-headers-${KVER}"
chmod 0755 "$HDR_STAGE"

make LOCALVERSION="${LOCALVER}" headers_install INSTALL_HDR_PATH="${HDR_STAGE}/usr/src/linux-headers-${KVER}"
find "${HDR_STAGE}/usr/src/linux-headers-${KVER}/include" -name '.*install*' -delete 2>/dev/null || true

cat > "${HDR_STAGE}/DEBIAN/control" <<EOF
Package: linux-headers-pipa
Version: ${PKG_VERSION}
Architecture: arm64
Section: kernel
Priority: optional
Provides: linux-headers
Maintainer: Pipa Ubuntu <noreply@pipa.linux>
Description: Linux kernel UAPI headers for Xiaomi Pad 6 (pipa)
 Linux ${KVER} userspace API header files installed under
 /usr/src/linux-headers-${KVER} for Xiaomi Pad 6 (pipa).
EOF
chmod 0644 "${HDR_STAGE}/DEBIAN/control"

HDR_DEB="${OUT_DIR}/linux-headers-pipa_${PKG_VERSION}_arm64.deb"
dpkg-deb --build --root-owner-group "$HDR_STAGE" "$HDR_DEB"
echo "[OK] Built ${HDR_DEB}"

# ---------------------------------------------------------------------------
# Package 3: pipa-kernel-flasher-hook
# ---------------------------------------------------------------------------
if [ "${SKIP_FLASHER_HOOK:-0}" != "1" ] && [ -f "$FLASHER_HOOK_SCRIPT" ]; then
    bash "$FLASHER_HOOK_SCRIPT" "$OUT_DIR"
else
    echo "[*] Skipping flasher hook .deb in build-kernel-debs.sh"
fi

printf '%s\n' "$KVER" > "${OUT_DIR}/.kernel_evr"
echo "[OK] Wrote kernel EVR '${KVER}' to ${OUT_DIR}/.kernel_evr"
