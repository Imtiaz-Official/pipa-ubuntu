#!/usr/bin/env bash
set -euo pipefail

# Rebuild Ubuntu 26.04 (resolute) libcamera packages with Xiaomi Pad 6
# ov13b10/hi846 sensor helpers and properties patches.
#
# Usage:
#   build-libcamera-debs.sh <pkg_dir> <out_dir>

if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <pkg_dir> <out_dir>" >&2
    exit 1
fi

PKG_DIR="$(realpath "$1")"
mkdir -p "$2"
OUT_DIR="$(realpath "$2")"

export DEBIAN_FRONTEND=noninteractive

log() {
    printf '[build-libcamera-debs] %s\n' "$*"
}

die() {
    printf '[build-libcamera-debs] ERROR: %s\n' "$*" >&2
    exit 1
}

enable_deb_src_and_universe() {
    local sources="/etc/apt/sources.list.d/ubuntu.sources"
    if [ -f "${sources}" ]; then
        sed -i -E 's/^Types:[[:space:]]*deb$/Types: deb deb-src/' "${sources}"
        sed -i '/^Components:/{ /universe/! s/$/ universe/ }' "${sources}"
    fi
    if [ -f /etc/apt/sources.list ]; then
        sed -i -E 's/^#[[:space:]]*(deb-src[[:space:]])/\1/' /etc/apt/sources.list || true
        sed -i -E '/^deb(-src)? /{ /universe/! s/$/ universe/ }' /etc/apt/sources.list || true
    fi
}

WORK_DIR="$(mktemp -d)"
cleanup() {
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

log "Enabling deb-src and universe in apt sources"
enable_deb_src_and_universe
apt-get update

log "Installing packaging tools and libcamera build dependencies"
apt-get install -y --no-install-recommends \
    dpkg-dev \
    devscripts \
    fakeroot \
    quilt \
    patch
apt-get build-dep -y libcamera

cd "${WORK_DIR}"
log "Fetching libcamera source package"
apt-get source libcamera

SRC_DIR="$(find "${WORK_DIR}" -maxdepth 1 -mindepth 1 -type d -name 'libcamera-*' | head -n1)"
[ -n "${SRC_DIR}" ] && [ -d "${SRC_DIR}" ] || die "Failed to locate unpacked libcamera source directory"

cd "${SRC_DIR}"

PATCHES=(
    "${PKG_DIR}/libcamera/0003-libipa-Add-OV13B10-and-Hi846-camera-sensor-helpers.patch"
    "${PKG_DIR}/libcamera/0004-libcamera-sensor-Add-OV13B10-sensor-properties.patch"
    "${PKG_DIR}/libcamera/0005-ipa-simple-Add-OV13B10-and-Hi846-tuning-files.patch"
    "${PKG_DIR}/libcamera/0006-ipa-simple-Speed-up-startup-AGC-convergence.patch"
)

SOURCE_FORMAT=""
if [ -f debian/source/format ]; then
    SOURCE_FORMAT="$(tr -d '\r\n' < debian/source/format)"
fi

if [ "${SOURCE_FORMAT}" = "3.0 (quilt)" ]; then
    log "Registering and applying patches in debian/patches (3.0 quilt)"
    export QUILT_PATCHES=debian/patches
    mkdir -p debian/patches
    # Ensure any existing Ubuntu patches are applied before adding ours
    quilt push -a >/dev/null 2>&1 || true

    for p in "${PATCHES[@]}"; do
        [ -f "${p}" ] || die "Missing patch: ${p}"
        pname="$(basename "${p}")"
        cp "${p}" "debian/patches/${pname}"
        if ! grep -qxF "${pname}" debian/patches/series 2>/dev/null; then
            printf '%s\n' "${pname}" >> debian/patches/series
        fi
        if ! quilt push "${pname}"; then
            log "quilt push failed cleanly for ${pname}, retrying with quilt push -f"
            quilt push -f "${pname}"
        fi
        quilt refresh "${pname}"
    done
else
    log "Applying patches directly with patch -p1"
    for p in "${PATCHES[@]}"; do
        [ -f "${p}" ] || die "Missing patch: ${p}"
        patch -p1 --no-backup-if-mismatch < "${p}"
    done
fi

grep -q 'CameraSensorHelperOv13b10' src/ipa/libipa/camera_sensor_helper.cpp || die "ov13b10 helper patch verification failed"
grep -q 'CameraSensorHelperHi846' src/ipa/libipa/camera_sensor_helper.cpp || die "hi846 helper patch verification failed"
grep -q '"ov13b10"' src/libcamera/sensor/camera_sensor_properties.cpp || die "ov13b10 properties patch verification failed"
test -f src/ipa/simple/data/hi846.yaml || die "hi846 SimpleIPA yaml missing"
test -f src/ipa/simple/data/ov13b10.yaml || die "ov13b10 SimpleIPA yaml missing"
grep -q "'ov13b10.yaml'" src/ipa/simple/data/meson.build || die "SimpleIPA meson registration failed"

export DEBEMAIL="pipa-builder@ubuntu.local"
export DEBFULLNAME="Pipa Ubuntu Builder"
UPSTREAM_VER="$(dpkg-parsechangelog -S Version)"
PIPA_LIBCAM_REV=2
dch --newversion "${UPSTREAM_VER}+pipa${PIPA_LIBCAM_REV}" --distribution "$(dpkg-parsechangelog -S Distribution)" "Add Xiaomi Pad 6 ov13b10/hi846 SoftISP tuning and fast startup AGC"

LIBCAMERA_EVR="$(dpkg-parsechangelog -S Version)"
log "Building libcamera version ${LIBCAMERA_EVR}"

export DEB_BUILD_OPTIONS="nocheck"
dpkg-buildpackage -b -uc -us -j"$(nproc)"

cd "${WORK_DIR}"
shopt -s nullglob
patterns=(
    'libcamera0.7_*.deb'
    'libcamera-ipa_*.deb'
    'libcamera-v4l2_*.deb'
    'gstreamer1.0-libcamera_*.deb'
    'libcamera-tools_*.deb'
)
copied=0
for pat in "${patterns[@]}"; do
    matches=( ${pat} )
    if [ "${#matches[@]}" -eq 0 ]; then
        die "Expected package pattern ${pat} was not produced"
    fi
    for deb in "${matches[@]}"; do
        cp -v "${deb}" "${OUT_DIR}/"
        copied=$((copied + 1))
    done
done

printf '%s\n' "${LIBCAMERA_EVR}" > "${OUT_DIR}/.libcamera_evr"
log "Copied ${copied} libcamera .deb packages to ${OUT_DIR} (version ${LIBCAMERA_EVR})"
