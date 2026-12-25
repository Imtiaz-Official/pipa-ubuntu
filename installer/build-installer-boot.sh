#!/usr/bin/env bash
#
# build-installer-boot.sh — Build RAM-only pipa-installer-boot.img (~18-22 MB)
#
# Modes:
#   1) Native ARM64 on Ubuntu/Debian (CI inside ubuntu:26.04 container):
#        ./installer/build-installer-boot.sh --deb-dir local-debs --out out/pipa-installer-boot.img
#   2) Native ARM64 on Fedora (CI inside fedora:45 container):
#        ./installer/build-installer-boot.sh --rpm-dir local-rpms --out out/pipa-installer-boot.img
#   3) Cross-build on x86_64 host (e.g. local WSL2) using an already-extracted kernel
#      and an ARM64 rootfs/sysroot directory (mounted root.img or extracted ARM64 tree):
#        ./installer/build-installer-boot.sh --kernel /path/to/kernel-with-dtb \
#            --sysroot /path/to/arm64-rootfs --out out/pipa-installer-boot.img
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RPM_DIR=""
DEB_DIR=""
KERNEL_BIN=""
SYSROOT=""
OUT_IMG=""
CC_BIN=""

while [ $# -gt 0 ]; do
    case "$1" in
        --rpm-dir) RPM_DIR="$2"; shift 2 ;;
        --deb-dir) DEB_DIR="$2"; shift 2 ;;
        --kernel)  KERNEL_BIN="$2"; shift 2 ;;
        --sysroot) SYSROOT="$2"; shift 2 ;;
        --out)     OUT_IMG="$2"; shift 2 ;;
        --cc)      CC_BIN="$2"; shift 2 ;;
        *) echo "Unknown arg: $1" >&2; exit 1 ;;
    esac
done

SYSROOT="${SYSROOT%/}"

if [ -z "$OUT_IMG" ]; then
    OUT_IMG="${SCRIPT_DIR}/pipa-installer-boot.img"
fi

HOST_ARCH="$(uname -m)"
if [ -z "$CC_BIN" ]; then
    if [ "$HOST_ARCH" = "aarch64" ]; then
        CC_BIN="gcc"
    else
        CC_BIN="aarch64-linux-gnu-gcc"
    fi
fi

if [ -n "$SYSROOT" ]; then
    SYSROOT="$(readlink -f "$SYSROOT")"
    SYSROOT="${SYSROOT%/}"
fi

WORK="$(mktemp -d /tmp/pipa-inst-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
ROOT="${WORK}/initramfs"
mkdir -p "${ROOT}"/{bin,sbin,usr/bin,usr/sbin,lib,lib64,lib/aarch64-linux-gnu,usr/lib/aarch64-linux-gnu,usr/lib64,dev,proc,sys,tmp,run,mnt/linux,etc}

# 1. Resolve kernel + appended DTB
KERNEL_FINAL="${WORK}/kernel-dtb"
if [ -n "$KERNEL_BIN" ]; then
    cp "$KERNEL_BIN" "$KERNEL_FINAL"
elif [ -n "$DEB_DIR" ]; then
    if ! command -v dpkg-deb >/dev/null 2>&1; then
        echo "ERROR: dpkg-deb is required for --deb-dir" >&2
        exit 1
    fi
    mkdir -p "${WORK}/krpm"
    extracted=0
    while IFS= read -r -d '' kdeb; do
        dpkg-deb -x "$kdeb" "${WORK}/krpm"
        extracted=$((extracted + 1))
    done < <(find "${DEB_DIR}" -maxdepth 1 -type f \( -name "linux-image-pipa*.deb" -o -name "linux-image-*.deb" \) ! -name "*-dbg*" -print0 | sort -z)
    if [ "$extracted" -eq 0 ]; then
        echo "ERROR: linux-image-pipa*.deb / linux-image-*.deb not found in ${DEB_DIR}" >&2
        exit 1
    fi
    VMLINUZ="$(find "${WORK}/krpm" \( -name "vmlinuz" -o -name "vmlinuz-*" \) -type f | sort | head -n 1)"
    DTB="$(find "${WORK}/krpm" \( -name "sm8250-xiaomi-pipa.dtb" -o -name "devicetree" \) -type f | head -n 1)"
    if [ -z "$VMLINUZ" ] || [ -z "$DTB" ]; then
        echo "ERROR: vmlinuz or sm8250-xiaomi-pipa.dtb/devicetree not found inside kernel .deb packages in ${DEB_DIR}" >&2
        exit 1
    fi
    cat "$VMLINUZ" "$DTB" > "$KERNEL_FINAL"
elif [ -n "$RPM_DIR" ]; then
    K_RPMS=("${RPM_DIR}"/kernel-pipa-core-*.rpm "${RPM_DIR}"/kernel-pipa-modules-*.rpm)
    mkdir -p "${WORK}/krpm"
    extracted=0
    for krpm in "${K_RPMS[@]}"; do
        [ -f "$krpm" ] || continue
        (cd "${WORK}/krpm" && rpm2cpio "$krpm" | cpio -idmu --quiet)
        extracted=$((extracted + 1))
    done
    if [ "$extracted" -eq 0 ]; then
        echo "ERROR: kernel-pipa-*.rpm not found in ${RPM_DIR}" >&2
        exit 1
    fi
    VMLINUZ="$(find "${WORK}/krpm" \( -name "vmlinuz" -o -name "vmlinuz-*" \) -type f | head -n 1)"
    DTB="$(find "${WORK}/krpm" \( -name "sm8250-xiaomi-pipa.dtb" -o -name "devicetree" \) -type f | head -n 1)"
    if [ -z "$VMLINUZ" ] || [ -z "$DTB" ]; then
        echo "ERROR: vmlinuz or sm8250-xiaomi-pipa.dtb/devicetree not found inside kernel-pipa RPMs in ${RPM_DIR}" >&2
        exit 1
    fi
    cat "$VMLINUZ" "$DTB" > "$KERNEL_FINAL"
else
    echo "ERROR: Provide either --deb-dir, --rpm-dir, or --kernel" >&2
    exit 1
fi

echo "[*] Kernel+DTB size: $(stat -c%s "$KERNEL_FINAL") bytes"

# 2. Compile static pipa_io helper for aarch64
echo "[*] Compiling static pipa_io with ${CC_BIN}..."
"$CC_BIN" -O2 -Wall -Wextra -static \
    -o "${ROOT}/bin/pipa_io" \
    "${SCRIPT_DIR}/initramfs/pipa_io.c"
if command -v aarch64-linux-gnu-strip >/dev/null 2>&1; then
    aarch64-linux-gnu-strip "${ROOT}/bin/pipa_io" || true
elif [ "$HOST_ARCH" = "aarch64" ] && command -v strip >/dev/null 2>&1; then
    strip "${ROOT}/bin/pipa_io" || true
fi

# Resolve a sysroot-relative path without letting absolute symlinks escape SYSROOT
resolve_sysroot_path() {
    local rel="$1"
    if [ -z "$SYSROOT" ]; then
        readlink -f "$rel"
        return
    fi
    local cur="$rel"
    local depth=0
    while [ -L "${SYSROOT}${cur}" ] && [ "$depth" -lt 20 ]; do
        local target
        target="$(readlink "${SYSROOT}${cur}")"
        if [ "${target#/}" != "$target" ]; then
            cur="$target"
        else
            local cur_dir
            cur_dir="$(dirname "$cur")"
            cur="$(readlink -m "${SYSROOT}${cur_dir}/${target}")"
            cur="${cur#${SYSROOT}}"
        fi
        depth=$((depth + 1))
    done
    printf '%s%s\n' "$SYSROOT" "$cur"
}

# Helper: copy an ELF binary (from SYSROOT or host /) plus all its needed shared libraries
copy_bin_with_libs() {
    local rel_path="$1"
    local dst_path="$2"
    local src="${SYSROOT}${rel_path}"
    if [ ! -e "$src" ] && [ ! -L "$src" ]; then
        return 1
    fi
    local real_src
    real_src="$(resolve_sysroot_path "$rel_path")"
    if [ ! -f "$real_src" ]; then
        return 1
    fi
    mkdir -p "${ROOT}$(dirname "$dst_path")"
    rm -f "${ROOT}${dst_path}"
    cp -f "$real_src" "${ROOT}${dst_path}"
    chmod 0755 "${ROOT}${dst_path}"

    # Copy DT_NEEDED & PT_INTERP recursively using readelf (works for both native and cross-arch!)
    local queue=("$real_src")
    local seen_file="${WORK}/copied_libs.txt"
    touch "$seen_file"

    while [ "${#queue[@]}" -gt 0 ]; do
        local cur="${queue[0]}"
        queue=("${queue[@]:1}")

        # Interpreter (e.g. /lib/ld-linux-aarch64.so.1 or /lib/aarch64-linux-gnu/ld-linux-aarch64.so.1)
        local interp
        interp="$(readelf -l "$cur" 2>/dev/null | sed -n 's/.*Requesting program interpreter: \(.*\)\]/\1/p' | head -n 1 || true)"
        if [ -n "$interp" ] && ! grep -qxF "INTERP:${interp}" "$seen_file"; then
            local interp_base
            interp_base="$(basename "$interp")"
            local interp_rel=""
            local interp_src=""
            for icand in "${interp}" \
                         "/lib/aarch64-linux-gnu/${interp_base}" \
                         "/usr/lib/aarch64-linux-gnu/${interp_base}" \
                         "/usr/lib64/${interp_base}" \
                         "/lib64/${interp_base}" \
                         "/usr/lib/${interp_base}" \
                         "/lib/${interp_base}"; do
                if [ -e "${SYSROOT}${icand}" ] || [ -L "${SYSROOT}${icand}" ]; then
                    local resolved_i
                    resolved_i="$(resolve_sysroot_path "$icand")"
                    if [ -f "$resolved_i" ]; then
                        interp_rel="$icand"
                        interp_src="$resolved_i"
                        break
                    fi
                fi
            done
            if [ -n "$interp_src" ]; then
                echo "INTERP:${interp}" >> "$seen_file"
                mkdir -p "${ROOT}$(dirname "$interp")"
                rm -f "${ROOT}${interp}"
                cp -f "$interp_src" "${ROOT}${interp}"
                chmod 0755 "${ROOT}${interp}"
                # Mirror dynamic loader into Debian/Ubuntu multiarch and /lib paths so both conventions resolve
                for mirror_dir in /lib /lib/aarch64-linux-gnu /usr/lib/aarch64-linux-gnu /lib64; do
                    mkdir -p "${ROOT}${mirror_dir}"
                    if [ ! -e "${ROOT}${mirror_dir}/${interp_base}" ]; then
                        ln -sf "$interp" "${ROOT}${mirror_dir}/${interp_base}" 2>/dev/null || true
                    fi
                done
            else
                echo "WARNING: ELF interpreter not found in sysroot: $interp" >&2
            fi
        fi

        # DT_NEEDED libraries
        local libs
        libs="$(readelf -d "$cur" 2>/dev/null | sed -n 's/.*(NEEDED).*Shared library: \[\(.*\)\]/\1/p' || true)"
        for lib in $libs; do
            if grep -qxF "$lib" "$seen_file"; then
                continue
            fi
            local found=""
            local real_lib=""
            for ldir in /lib/aarch64-linux-gnu /usr/lib/aarch64-linux-gnu /usr/lib64 /lib64 /usr/lib /lib; do
                if [ -e "${SYSROOT}${ldir}/${lib}" ] || [ -L "${SYSROOT}${ldir}/${lib}" ]; then
                    local cand_real
                    cand_real="$(resolve_sysroot_path "${ldir}/${lib}")"
                    if [ -f "$cand_real" ]; then
                        found="${ldir}/${lib}"
                        real_lib="$cand_real"
                        break
                    fi
                fi
            done
            if [ -n "$found" ]; then
                echo "$lib" >> "$seen_file"
                mkdir -p "${ROOT}$(dirname "$found")"
                rm -f "${ROOT}${found}"
                cp -f "$real_lib" "${ROOT}${found}"
                chmod 0755 "${ROOT}${found}"
                # Mirror into Debian/Ubuntu multiarch (/lib/aarch64-linux-gnu) and Fedora (/lib64) dirs
                for mirror_dir in /lib/aarch64-linux-gnu /usr/lib/aarch64-linux-gnu /lib64 /usr/lib64 /lib; do
                    mkdir -p "${ROOT}${mirror_dir}"
                    if [ "$found" != "${mirror_dir}/${lib}" ] && [ ! -e "${ROOT}${mirror_dir}/${lib}" ]; then
                        ln -sf "$found" "${ROOT}${mirror_dir}/${lib}" 2>/dev/null || true
                    fi
                done
                queue+=("$real_lib")
            else
                echo "WARNING: shared lib not found in sysroot: $lib (needed by $cur)" >&2
            fi
        done
    done
    return 0
}

find_and_copy() {
    local name="$1"
    local dst="$2"
    shift 2
    for cand in "$@"; do
        if copy_bin_with_libs "$cand" "$dst"; then
            echo "  [+] ${name} <- ${SYSROOT}${cand}"
            return 0
        fi
    done
    echo "ERROR: required ARM64 tool '${name}' not found in sysroot '${SYSROOT:-/}'" >&2
    return 1
}

copy_optional_bin() {
    local name="$1"
    local dst="$2"
    shift 2
    for cand in "$@"; do
        if copy_bin_with_libs "$cand" "$dst"; then
            echo "  [+] ${name} <- ${SYSROOT}${cand}"
            return 0
        fi
    done
    return 0
}

echo "[*] Populating ARM64 tools into initramfs (sysroot='${SYSROOT:-/}')..."

# BusyBox (provides sh, mount, umount, awk, grep, stat, sha256sum, base64, gzip, usleep, tr, etc.)
find_and_copy "busybox" "/bin/busybox" \
    /usr/sbin/busybox /sbin/busybox /usr/bin/busybox /bin/busybox

# Create standard BusyBox applets symlinks
for app in sh ash mount umount mkdir rm cp mv cat ls ln chmod sync sleep usleep \
           awk grep sed tr stat sha256sum base64 gzip gunzip head tail cut wc \
           echo printf dd blockdev reboot poweroff dmesg ps kill readlink; do
    ln -sf busybox "${ROOT}/bin/${app}"
done

# Partitioning & filesystem tools (required + Ubuntu/Fedora utilities)
find_and_copy "sgdisk" "/sbin/sgdisk" /usr/sbin/sgdisk /sbin/sgdisk /usr/bin/sgdisk /bin/sgdisk
find_and_copy "e2fsck" "/sbin/e2fsck" /usr/sbin/e2fsck /sbin/e2fsck /usr/bin/e2fsck /bin/e2fsck
find_and_copy "mkfs.vfat" "/sbin/mkfs.vfat" /usr/sbin/mkfs.vfat /sbin/mkfs.vfat /usr/sbin/mkfs.fat /sbin/mkfs.fat /usr/bin/mkfs.vfat /bin/mkfs.vfat

# Partitioning/ext4 companions (present on Ubuntu 26.04 and Fedora)
copy_optional_bin "parted" "/sbin/parted" /usr/sbin/parted /sbin/parted /usr/bin/parted /bin/parted
copy_optional_bin "mke2fs" "/sbin/mke2fs" /usr/sbin/mke2fs /sbin/mke2fs /usr/bin/mke2fs /bin/mke2fs
copy_optional_bin "resize2fs" "/sbin/resize2fs" /usr/sbin/resize2fs /sbin/resize2fs /usr/bin/resize2fs /bin/resize2fs
copy_optional_bin "partprobe" "/sbin/partprobe" /usr/sbin/partprobe /sbin/partprobe /usr/bin/partprobe /bin/partprobe
copy_optional_bin "blockdev" "/sbin/blockdev" /usr/sbin/blockdev /sbin/blockdev /usr/bin/blockdev /bin/blockdev

[ -x "${ROOT}/sbin/mke2fs" ] && ln -sf mke2fs "${ROOT}/sbin/mkfs.ext4"
[ -x "${ROOT}/sbin/e2fsck" ] && ln -sf e2fsck "${ROOT}/sbin/fsck.ext4"

# Install /init agent script (ensure LF line endings)
tr -d '\r' < "${SCRIPT_DIR}/initramfs/pipa-installer-agent.sh" > "${ROOT}/init"
chmod 0755 "${ROOT}/init"

# Pack initramfs with zstd (supported by kernel-pipa CONFIG_RD_ZSTD=y) or gzip fallback
INITRD="${WORK}/initrd.img"
echo "[*] Packing initramfs..."
(
    cd "${ROOT}"
    find . -print0 | cpio --null -ov --format=newc --quiet | zstd -19 -T0 > "${INITRD}"
)
echo "[*] Initramfs size: $(stat -c%s "${INITRD}") bytes"

# Assemble Android boot image using exact Xiaomi Pad 6 (pipa) mkbootimg geometry
mkdir -p "$(dirname "$OUT_IMG")"
mkbootimg \
    --kernel "${KERNEL_FINAL}" \
    --ramdisk "${INITRD}" \
    --cmdline "console=tty0 fbcon=rotate:1 loglevel=3" \
    --base 0x00000000 \
    --kernel_offset 0x00008000 \
    --ramdisk_offset 0x01000000 \
    --tags_offset 0x00000100 \
    --pagesize 4096 \
    --header_version 0 \
    -o "${OUT_IMG}"

echo "[OK] Built ${OUT_IMG} ($(stat -c%s "${OUT_IMG}") bytes)"
