#!/usr/bin/env bash
set -euo pipefail

# Build hardware, firmware, audio, sensor, and metapackage .deb packages
# for Xiaomi Pad 6 (pipa) inside an ARM64 Ubuntu 26.04 (resolute) container.
#
# Usage:
#   build-pipa-debs.sh <pkg_dir> <ubuntu_repo_dir> <out_dir>

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <pkg_dir> <ubuntu_repo_dir> <out_dir>" >&2
    exit 1
fi

PKG_DIR="$(realpath "$1")"
UBUNTU_REPO_DIR="$(realpath "$2")"
mkdir -p "$3"
OUT_DIR="$(realpath "$3")"

export DEBIAN_FRONTEND=noninteractive

log() {
    printf '[build-pipa-debs] %s\n' "$*"
}

die() {
    printf '[build-pipa-debs] ERROR: %s\n' "$*" >&2
    exit 1
}

retry_curl() {
    local url="$1"
    local dest="$2"
    curl -fsSL --retry 3 --retry-delay 2 -o "${dest}" "${url}"
}

enable_universe_repo() {
    local sources="/etc/apt/sources.list.d/ubuntu.sources"
    if [ -f "${sources}" ]; then
        sed -i '/^Components:/{ /universe/! s/$/ universe/ }' "${sources}"
    fi
    if [ -f /etc/apt/sources.list ]; then
        sed -i -E '/^deb /{ /universe/! s/$/ universe/ }' /etc/apt/sources.list || true
    fi
}

compute_shlib_deps() {
    local stage="$1"
    local extra_lib_dir="${2:-}"
    local tmp_deb_dir
    tmp_deb_dir="$(mktemp -d)"
    mkdir -p "${tmp_deb_dir}/debian"
    printf 'Source: tmp\n\nPackage: tmp\nArchitecture: arm64\n' > "${tmp_deb_dir}/debian/control"

    local -a shlib_args=("--ignore-missing-info" "-O")
    if [ -n "${extra_lib_dir}" ] && [ -d "${extra_lib_dir}" ]; then
        shlib_args+=("-l${extra_lib_dir}")
    fi

    local f
    local has_elf=0
    while IFS= read -r -d '' f; do
        if file -b "${f}" | grep -q '^ELF '; then
            shlib_args+=("-e${f}")
            has_elf=1
        fi
    done < <(find "${stage}" -type f -print0)

    local deps=""
    if [ "${has_elf}" -eq 1 ]; then
        local out
        if out="$(cd "${tmp_deb_dir}" && dpkg-shlibdeps "${shlib_args[@]}" 2>/dev/null)"; then
            deps="${out#shlibs:Depends=}"
        fi
    fi

    rm -rf "${tmp_deb_dir}"
    printf '%s' "${deps}"
}

join_deps() {
    local result=""
    local item
    for item in "$@"; do
        item="$(printf '%s' "${item}" | sed -E 's/^[[:space:],]+|[[:space:],]+$//g')"
        [ -n "${item}" ] || continue
        if [ -z "${result}" ]; then
            result="${item}"
        else
            result="${result}, ${item}"
        fi
    done
    printf '%s' "${result}"
}

build_deb() {
    local stage="$1"
    local deb_filename="$2"
    dpkg-deb --build --root-owner-group "${stage}" "${OUT_DIR}/${deb_filename}"
    log "Built ${OUT_DIR}/${deb_filename}"
}

WORK_DIR="$(mktemp -d)"
cleanup() {
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

log "Enabling universe component and installing build dependencies"
enable_universe_repo
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    tar \
    gzip \
    xz-utils \
    file \
    dpkg-dev \
    build-essential \
    meson \
    ninja-build \
    pkg-config \
    libprotobuf-c-dev \
    protobuf-c-compiler \
    protobuf-compiler \
    libglib2.0-dev \
    libgudev-1.0-dev \
    libqmi-glib-dev \
    libqrtr-glib-dev \
    libudev-dev \
    systemd-dev \
    libpolkit-gobject-1-dev \
    python3-dev \
    gtk-doc-tools

# ---------------------------------------------------------------------------
# a) xiaomi-pipa-firmware_1.1-2_all.deb
# ---------------------------------------------------------------------------
build_xiaomi_pipa_firmware() {
    log "Building xiaomi-pipa-firmware_1.1-2_all.deb"
    local commit="842d35beffeda8c6d1b0e611b335543bf0e6b41e"
    local fw_work="${WORK_DIR}/xiaomi-pipa-firmware"
    local stage="${fw_work}/stage"
    mkdir -p "${fw_work}" "${stage}/DEBIAN"

    retry_curl \
        "https://github.com/pipa-mainline/xiaomi-pipa-firmware/archive/${commit}.tar.gz" \
        "${fw_work}/fw.tar.gz"
    tar -xzf "${fw_work}/fw.tar.gz" -C "${fw_work}"
    local src="${fw_work}/xiaomi-pipa-firmware-${commit}"

    local manifest_base="https://raw.githubusercontent.com/pocketblue/packages/main/sm8250/xiaomi-pipa-firmware"
    local m
    for m in awinic_firmware.files dsp_firmware.files qcom_firmware.files novatek_firmware.files; do
        retry_curl "${manifest_base}/${m}" "${fw_work}/${m}"
    done

    local fw
    while IFS= read -r fw; do
        fw="${fw%$'\r'}"
        [ -n "${fw}" ] || continue
        install -Dm644 "${src}/${fw}" "${stage}/usr/lib/firmware/awinic/$(basename "${fw}")"
    done < "${fw_work}/awinic_firmware.files"

    while IFS= read -r fw; do
        fw="${fw%$'\r'}"
        fw="${fw#/}"
        [ -n "${fw}" ] || continue
        install -Dm644 "${src}/${fw}" "${stage}/${fw}"
    done < "${fw_work}/dsp_firmware.files"

    while IFS= read -r fw; do
        fw="${fw%$'\r'}"
        [ -n "${fw}" ] || continue
        install -Dm644 "${src}/${fw}" "${stage}/usr/lib/firmware/qcom/sm8250/xiaomi/pipa/$(basename "${fw}")"
    done < "${fw_work}/qcom_firmware.files"

    while IFS= read -r fw; do
        fw="${fw%$'\r'}"
        [ -n "${fw}" ] || continue
        install -Dm644 "${src}/${fw}" "${stage}/usr/lib/firmware/novatek/$(basename "${fw}")"
    done < "${fw_work}/novatek_firmware.files"

    cat > "${stage}/DEBIAN/control" <<'EOF'
Package: xiaomi-pipa-firmware
Version: 1.1-2
Architecture: all
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: misc
Priority: optional
Description: Firmware for Xiaomi Pad 6 (pipa)
 Proprietary firmware blobs for touchscreen, GPU, audio, and Hexagon DSPs
 on Xiaomi Pad 6 (sm8250/pipa).
EOF

    build_deb "${stage}" "xiaomi-pipa-firmware_1.1-2_all.deb"
}

# ---------------------------------------------------------------------------
# b) hexagonrpc_0.5.0-1_arm64.deb
# ---------------------------------------------------------------------------
build_hexagonrpc() {
    log "Building hexagonrpc_0.5.0-1_arm64.deb"
    local hex_work="${WORK_DIR}/hexagonrpc"
    local stage="${hex_work}/stage"
    mkdir -p "${hex_work}" "${stage}/DEBIAN"

    retry_curl \
        "https://github.com/linux-msm/hexagonrpc/archive/refs/tags/v0.5.0.tar.gz" \
        "${hex_work}/hexagonrpc.tar.gz"
    tar -xzf "${hex_work}/hexagonrpc.tar.gz" -C "${hex_work}"
    local src="${hex_work}/hexagonrpc-0.5.0"

    meson setup "${src}/build" "${src}" --prefix=/usr --libdir=lib/aarch64-linux-gnu
    ninja -C "${src}/build"
    DESTDIR="${stage}" ninja -C "${src}/build" install

    if [ -d "${stage}/usr/lib/aarch64-linux-gnu/systemd/system" ]; then
        mkdir -p "${stage}/usr/lib/systemd/system"
        mv "${stage}/usr/lib/aarch64-linux-gnu/systemd/system/"* "${stage}/usr/lib/systemd/system/"
        rmdir "${stage}/usr/lib/aarch64-linux-gnu/systemd/system" || true
        rmdir "${stage}/usr/lib/aarch64-linux-gnu/systemd" || true
    fi

    install -d -m755 "${stage}/usr/lib/udev/rules.d"
    cat > "${stage}/usr/lib/udev/rules.d/10-fastrpc.rules" <<'EOF'
SUBSYSTEM=="misc", KERNEL=="fastrpc-*", OWNER="fastrpc", GROUP="fastrpc", MODE="600"
EOF
    chmod 0644 "${stage}/usr/lib/udev/rules.d/10-fastrpc.rules"

    install -d -m755 "${stage}/usr/lib/sysusers.d"
    cat > "${stage}/usr/lib/sysusers.d/fastrpc.conf" <<'EOF'
u fastrpc - "FastRPC" /var/lib/fastrpc -
EOF
    chmod 0644 "${stage}/usr/lib/sysusers.d/fastrpc.conf"

    local shlibs
    shlibs="$(compute_shlib_deps "${stage}" "${stage}/usr/lib/aarch64-linux-gnu")"
    if [ -z "${shlibs}" ]; then
        shlibs="libc6, libprotobuf-c1"
    fi
    local depends
    depends="$(join_deps "${shlibs}" "systemd")"

    cat > "${stage}/DEBIAN/control" <<EOF
Package: hexagonrpc
Version: 0.5.0-1
Architecture: arm64
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: libs
Priority: optional
Depends: ${depends}
Description: FastRPC remote procedure call daemon and library for Qualcomm DSPs
 Userspace FastRPC ioctl wrapper and hexagonrpcd daemon for serving firmware
 and sensor registry files to Qualcomm Hexagon DSPs.
EOF

    cat > "${stage}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    if command -v systemd-sysusers >/dev/null 2>&1; then
        systemd-sysusers /usr/lib/sysusers.d/fastrpc.conf || true
    fi
    if ! getent group fastrpc >/dev/null 2>&1; then
        groupadd -r fastrpc || true
    fi
    if ! getent passwd fastrpc >/dev/null 2>&1; then
        useradd -r -g fastrpc -d /var/lib/fastrpc -s /usr/sbin/nologin -c "FastRPC" fastrpc || true
    fi
    mkdir -p /var/lib/fastrpc
    chown fastrpc:fastrpc /var/lib/fastrpc || true
    ldconfig
    if command -v systemctl >/dev/null 2>&1; then
        systemctl enable hexagonrpcd-sdsp.service >/dev/null 2>&1 || true
    fi
fi

exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/postinst"

    build_deb "${stage}" "hexagonrpc_0.5.0-1_arm64.deb"
}

# ---------------------------------------------------------------------------
# c) libssc_0.4.4-1_arm64.deb (also installed to /usr for iio-sensor-proxy)
# ---------------------------------------------------------------------------
build_libssc() {
    log "Building libssc_0.4.4-1_arm64.deb"
    local ssc_work="${WORK_DIR}/libssc"
    local stage="${ssc_work}/stage"
    mkdir -p "${ssc_work}" "${stage}/DEBIAN"

    retry_curl \
        "https://codeberg.org/DylanVanAssche/libssc/archive/v0.4.4.tar.gz" \
        "${ssc_work}/libssc.tar.gz"
    tar -xzf "${ssc_work}/libssc.tar.gz" -C "${ssc_work}"

    local src=""
    if [ -d "${ssc_work}/libssc" ]; then
        src="${ssc_work}/libssc"
    else
        src="$(find "${ssc_work}" -maxdepth 1 -mindepth 1 -type d ! -name stage | head -n1)"
    fi
    [ -n "${src}" ] && [ -d "${src}" ] || die "Failed to locate unpacked libssc source directory"

    meson setup "${src}/build" "${src}" --prefix=/usr --libdir=lib/aarch64-linux-gnu
    ninja -C "${src}/build"

    # Install headers, pkgconfig, and shared libraries onto builder container
    ninja -C "${src}/build" install
    ldconfig

    # Install runtime artifacts into staging .deb
    DESTDIR="${stage}" ninja -C "${src}/build" install

    local shlibs
    shlibs="$(compute_shlib_deps "${stage}" "${stage}/usr/lib/aarch64-linux-gnu")"
    if [ -z "${shlibs}" ]; then
        shlibs="libc6, libglib2.0-0t64, libprotobuf-c1, libqmi-glib5"
    fi

    cat > "${stage}/DEBIAN/control" <<EOF
Package: libssc
Version: 0.4.4-1
Architecture: arm64
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: libs
Priority: optional
Depends: ${shlibs}
Description: Library to expose Qualcomm Sensor Core (SSC) sensors
 GLib-based library and ssccli tool communicating with the Qualcomm Sensor
 Core DSP over QMI/QRTR.
EOF

    cat > "${stage}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    ldconfig
fi

exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/postinst"

    build_deb "${stage}" "libssc_0.4.4-1_arm64.deb"
}

# ---------------------------------------------------------------------------
# d) iio-sensor-proxy_3.9-1+pipa1_arm64.deb (Version: 1:3.9-1+pipa1)
# ---------------------------------------------------------------------------
build_iio_sensor_proxy() {
    log "Building iio-sensor-proxy_3.9-1+pipa1_arm64.deb"
    local commit="0085ddf8ecb173a1c5fcf2344aa40e561125354f"
    local isp_work="${WORK_DIR}/iio-sensor-proxy"
    local stage="${isp_work}/stage"
    local src="${isp_work}/iio-sensor-proxy-${commit}"
    mkdir -p "${isp_work}" "${stage}/DEBIAN" "${src}"

    # Use git smart HTTP rather than GitLab archive tarballs (which Anubis/bot gates may serve as HTML)
    git init -q "${src}"
    git -C "${src}" remote add origin "https://gitlab.freedesktop.org/hadess/iio-sensor-proxy.git"
    git -C "${src}" fetch --depth=1 origin "${commit}"
    git -C "${src}" checkout -q FETCH_HEAD

    retry_curl \
        "https://raw.githubusercontent.com/pocketblue/packages/main/common/iio-sensor-proxy/0001-WIP-iio-sensor-proxy.c-Do-not-exit-based-on-sensor-e.patch" \
        "${isp_work}/0001-hotplug.patch"

    patch -d "${src}" -p1 < "${isp_work}/0001-hotplug.patch"

    meson setup "${src}/build" "${src}" \
        --prefix=/usr \
        --libdir=lib/aarch64-linux-gnu \
        -Dgtk_doc=false \
        -Dgtk-tests=false \
        -Dtests=false \
        -Dssc-support=enabled \
        -Dsystemdsystemunitdir=/usr/lib/systemd/system \
        -Dudevrulesdir=/usr/lib/udev/rules.d
    ninja -C "${src}/build"
    DESTDIR="${stage}" ninja -C "${src}/build" install

    local shlibs
    shlibs="$(compute_shlib_deps "${stage}")"
    if [ -z "${shlibs}" ]; then
        shlibs="libc6, libglib2.0-0t64, libgudev-1.0-0, libpolkit-gobject-1-0"
    fi
    local depends
    depends="$(join_deps "libssc (>= 0.4.4)" "${shlibs}")"

    cat > "${stage}/DEBIAN/control" <<EOF
Package: iio-sensor-proxy
Version: 1:3.9-1+pipa1
Architecture: arm64
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: utils
Priority: optional
Depends: ${depends}
Description: IIO sensors to D-Bus proxy (built with libssc support)
 iio-sensor-proxy built with Qualcomm Sensor Core (libssc) support and
 hotplug wait patch for Xiaomi Pad 6 (pipa).
EOF

    cat > "${stage}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    if command -v udevadm >/dev/null 2>&1; then
        udevadm control --reload-rules >/dev/null 2>&1 || true
    fi
    if command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload >/dev/null 2>&1 || true
    fi
fi

exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/postinst"

    build_deb "${stage}" "iio-sensor-proxy_3.9-1+pipa1_arm64.deb"
}

# ---------------------------------------------------------------------------
# e) bootmac_0.6.0-1_all.deb
# ---------------------------------------------------------------------------
build_bootmac() {
    log "Building bootmac_0.6.0-1_all.deb"
    local bm_work="${WORK_DIR}/bootmac"
    local stage="${bm_work}/stage"
    mkdir -p "${bm_work}" "${stage}/DEBIAN"

    retry_curl \
        "https://gitlab.postmarketos.org/postmarketOS/bootmac/-/archive/v0.6.0/bootmac-v0.6.0.tar.gz" \
        "${bm_work}/bootmac.tar.gz"
    tar -xzf "${bm_work}/bootmac.tar.gz" -C "${bm_work}"
    local src="${bm_work}/bootmac-v0.6.0"

    install -Dm755 "${src}/bootmac" "${stage}/usr/bin/bootmac"
    install -Dm644 "${src}/bootmac-bluetooth.service" "${stage}/usr/lib/systemd/system/bootmac-bluetooth.service"
    install -Dm644 "${src}/bootmac-wifi.rules" "${stage}/usr/lib/udev/rules.d/70-bootmac-wifi.rules"

    cat > "${stage}/DEBIAN/control" <<'EOF'
Package: bootmac
Version: 0.6.0-1
Architecture: all
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: net
Priority: optional
Depends: systemd, udev, bluez, iproute2
Description: Configure deterministic WLAN and Bluetooth MAC addresses at boot
 Sets deterministic locally-administered MAC addresses for WLAN and Bluetooth
 interfaces using device identity.
EOF

    cat > "${stage}/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    if command -v systemctl >/dev/null 2>&1; then
        systemctl enable bootmac-bluetooth.service >/dev/null 2>&1 || true
    fi
fi

exit 0
EOF
    chmod 0755 "${stage}/DEBIAN/postinst"

    build_deb "${stage}" "bootmac_0.6.0-1_all.deb"
}

# ---------------------------------------------------------------------------
# f) pipa-sensors_1.2-1_all.deb
# ---------------------------------------------------------------------------
build_pipa_sensors() {
    log "Building pipa-sensors_1.2-1_all.deb"
    local stage="${WORK_DIR}/pipa-sensors/stage"
    mkdir -p "${stage}/DEBIAN" \
        "${stage}/usr/lib/udev/rules.d" \
        "${stage}/usr/share/hexagonrpcd"

    cat > "${stage}/usr/lib/udev/rules.d/81-libssc-xiaomi-pipa.rules" <<'EOF'
# iio-sensor-proxy with libssc: accelerometer mount matrix

SUBSYSTEM=="misc", KERNEL=="fastrpc-*", ENV{ACCEL_MOUNT_MATRIX}+="-1, 0, 0; 0, -1, 0; 0, 0, -1"
EOF
    chmod 0644 "${stage}/usr/lib/udev/rules.d/81-libssc-xiaomi-pipa.rules"

    cat > "${stage}/usr/share/hexagonrpcd/hexagonrpcd-sdsp.conf" <<'EOF'
hexagonrpcd_fw_dir="/usr/share/qcom/sm8250/Xiaomi/pipa"
EOF
    chmod 0644 "${stage}/usr/share/hexagonrpcd/hexagonrpcd-sdsp.conf"

    cat > "${stage}/DEBIAN/control" <<'EOF'
Package: pipa-sensors
Version: 1.2-1
Architecture: all
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: misc
Priority: optional
Depends: xiaomi-pipa-firmware, iio-sensor-proxy, hexagonrpc
Description: Sensor udev and hexagonrpcd configuration for Xiaomi Pad 6 (pipa)
 Configures accelerometer mount matrix for libssc and firmware directory for
 hexagonrpcd-sdsp on Xiaomi Pad 6.
EOF

    build_deb "${stage}" "pipa-sensors_1.2-1_all.deb"
}

# ---------------------------------------------------------------------------
# g) pipa-sound-conf_2.2-1_all.deb
# ---------------------------------------------------------------------------
build_pipa_sound_conf() {
    log "Building pipa-sound-conf_2.2-1_all.deb"
    local src="${PKG_DIR}/pipa-sound-conf"
    local stage="${WORK_DIR}/pipa-sound-conf/stage"
    mkdir -p "${stage}/DEBIAN"

    install -Dm644 "${src}/xiaomi-pipa.conf" "${stage}/usr/share/alsa/ucm2/conf.d/sm8250/Xiaomi Pad 6.conf"
    install -Dm644 "${src}/hifi.conf" "${stage}/usr/share/alsa/ucm2/Qualcomm/sm8250/HiFi_pipa.conf"
    install -Dm644 "${src}/HDMI_pipa.conf" "${stage}/usr/share/alsa/ucm2/Qualcomm/sm8250/HDMI_pipa.conf"

    ln -s "Xiaomi Pad 6.conf" "${stage}/usr/share/alsa/ucm2/conf.d/sm8250/Xiaomi-Pad6-pipa-M82.conf"
    ln -s "Xiaomi Pad 6.conf" "${stage}/usr/share/alsa/ucm2/conf.d/sm8250/xiaomi-XiaomiPad6-.conf"

    install -Dm644 "${src}/wireplumber.conf" "${stage}/usr/share/wireplumber/wireplumber.conf.d/51-pipa.conf"
    install -Dm644 "${src}/pipewire-speaker-dsp.conf" "${stage}/usr/share/pipewire/pipewire.conf.d/51-pipa-speaker-dsp.conf"

    cat > "${stage}/DEBIAN/control" <<'EOF'
Package: pipa-sound-conf
Version: 2.2-1
Architecture: all
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: sound
Priority: optional
Depends: pipewire, wireplumber, alsa-ucm-conf
Description: Sound configuration for Xiaomi Pad 6 (pipa)
 ALSA UCM2 profiles, WirePlumber rules, and PipeWire speaker protection DSP
 configuration for Xiaomi Pad 6 (sm8250).
EOF

    build_deb "${stage}" "pipa-sound-conf_2.2-1_all.deb"
}

# ---------------------------------------------------------------------------
# h) pipa-sensor-restart (.spec-derived Version-Release)
# ---------------------------------------------------------------------------
build_pipa_sensor_restart() {
    local src="${PKG_DIR}/pipa-sensor-restart/pipa-sensor-restart"
    local spec="${PKG_DIR}/pipa-sensor-restart/pipa-sensor-restart.spec"
    local ver="0.1"
    local rel="6"
    if [ -f "${spec}" ]; then
        ver="$(sed -n 's/^Version:[[:space:]]*//p' "${spec}" | head -n1 | tr -d '\r')"
        rel="$(sed -n 's/^Release:[[:space:]]*\([0-9]*\).*/\1/p' "${spec}" | head -n1 | tr -d '\r')"
        ver="${ver:-0.1}"
        rel="${rel:-6}"
    fi
    local deb_ver="${ver}-${rel}"
    log "Building pipa-sensor-restart_${deb_ver}_all.deb"
    local stage="${WORK_DIR}/pipa-sensor-restart/stage"
    mkdir -p "${stage}/DEBIAN"

    install -Dm755 "${src}" "${stage}/usr/lib/systemd/system-sleep/pipa-sensor-restart"
    install -Dm755 "${src}" "${stage}/usr/local/bin/pipa-sensor-restart"

    cat > "${stage}/DEBIAN/control" <<EOF
Package: pipa-sensor-restart
Version: ${deb_ver}
Architecture: all
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: misc
Priority: optional
Depends: systemd
Description: Systemd wakeup script restarting iio-sensor-proxy and hexagonrpcd-sdsp
 Restarts hexagonrpcd-sdsp and iio-sensor-proxy after resume from suspend to
 keep sensors operational on Xiaomi Pad 6 (pipa).
EOF

    build_deb "${stage}" "pipa-sensor-restart_${deb_ver}_all.deb"
}

# ---------------------------------------------------------------------------
# i) pipa-kernel-flasher-hook (if builder script is present)
# ---------------------------------------------------------------------------
build_flasher_hook() {
    local hook_script="${UBUNTU_REPO_DIR}/packaging/kernel-flasher-hook/build-flasher-hook-deb.sh"
    if [ -f "${hook_script}" ]; then
        log "Building pipa-kernel-flasher-hook via ${hook_script}"
        bash "${hook_script}" "${OUT_DIR}"
    else
        log "Skipping kernel-flasher-hook (${hook_script} not found)"
    fi
}

# ---------------------------------------------------------------------------
# j) pipa-vte-touch (if builder script is present)
# ---------------------------------------------------------------------------
build_vte_touch() {
    local vte_script="${UBUNTU_REPO_DIR}/packaging/vte-touch/build-vte-touch-deb.sh"
    if [ -f "${vte_script}" ]; then
        log "Building pipa-vte-touch via ${vte_script}"
        bash "${vte_script}" "${OUT_DIR}"
    else
        log "Skipping vte-touch (${vte_script} not found)"
    fi
}

# ---------------------------------------------------------------------------
# k) pipa-metapkg_2.0-7_arm64.deb
# ---------------------------------------------------------------------------
build_pipa_metapkg() {
    log "Building pipa-metapkg_2.0-7_arm64.deb"
    local stage="${WORK_DIR}/pipa-metapkg/stage"
    mkdir -p "${stage}/DEBIAN"

    cat > "${stage}/DEBIAN/control" <<'EOF'
Package: pipa-metapkg
Version: 2.0-7
Architecture: arm64
Maintainer: Pipa Ubuntu <pipa@ubuntu.local>
Section: metapackages
Priority: optional
Depends: linux-image-pipa, xiaomi-pipa-firmware, linux-firmware-qualcomm-wireless, linux-firmware-qualcomm-graphics, linux-firmware-qualcomm-misc, pipa-sound-conf, bootmac, pipa-sensors, pipa-sensor-restart, pipa-kernel-flasher-hook, pipa-vte-touch, qbootctl, hexagonrpc, libssc, iio-sensor-proxy, rfkill, iw, zstd
Description: Xiaomi Pad 6 support metapackage
 Pulls in the kernel, firmware, audio, sensor, bootmac, touch-scroll, and
 flasher packages required for Ubuntu on Xiaomi Pad 6 (pipa).
EOF

    build_deb "${stage}" "pipa-metapkg_2.0-7_arm64.deb"
}

build_xiaomi_pipa_firmware
build_hexagonrpc
build_libssc
build_iio_sensor_proxy
build_bootmac
build_pipa_sensors
build_pipa_sound_conf
build_pipa_sensor_restart
build_flasher_hook
build_vte_touch
build_pipa_metapkg

log "All pipa hardware .deb packages built in ${OUT_DIR}"
