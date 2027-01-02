#!/bin/bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

rootfs_dir="${REPO_ROOT}/build.rootfs"
image_dir="${REPO_ROOT}/images"
image_mnt="${REPO_ROOT}/mnt_image"
skel_dir="${REPO_ROOT}/rootfs.skeleton"
local_debs_dir="${REPO_ROOT}/local-debs"

date="$(date +%Y%m%d)"
de_name="${1:-gnome}"
profile=""
ubuntu_ver="${UBUNTU_VERSION:-26.04}"
ubuntu_codename="${UBUNTU_CODENAME:-resolute}"
ubuntu_mirror="${UBUNTU_MIRROR:-http://ports.ubuntu.com/ubuntu-ports}"
os_release="ubuntu-${ubuntu_ver}"
release_type="${RELEASE_TYPE:-}"

get_de_name() {
    echo "### Flavor:"
    case "$de_name" in
        tty)
            echo "### tty chosen"
            profile=""
            ;;
        gnome)
            echo "### GNOME chosen"
            profile="gnome"
            ;;
        mount|umount|unmount)
            profile="gnome"
            ;;
        *)
            echo "### Unknown flavor '$de_name', defaulting to GNOME ..."
            profile="gnome"
            ;;
    esac
}

get_de_name

next_revision() {
    local base="$1"
    local max=0
    local n

    shopt -s nullglob
    for d in "$image_dir/${base}-"*; do
        [[ -d "$d" ]] || continue
        n="${d##*-}"
        [[ "$n" =~ ^[0-9]+$ ]] || continue
        (( n > max )) && max="$n"
    done
    shopt -u nullglob

    echo $((max + 1))
}

if [[ -n "$profile" ]]; then
    base_name="pipa-${os_release}-${profile}-${date}${release_type:+-${release_type}}"
else
    base_name="pipa-${os_release}-tty-${date}${release_type:+-${release_type}}"
fi
image_revision="$(next_revision "$base_name")"
image_name="${base_name}-${image_revision}"

ROOTFS_UUID="$(cat /proc/sys/kernel/random/uuid)"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "You must be root to run this script." >&2
    exit 1
fi

unmount_tree() {
    local target="$1"
    local sub
    for sub in dev/pts dev proc sys run; do
        if mountpoint -q "${target}/${sub}" 2>/dev/null || [[ -n "$(findmnt -n "${target}/${sub}" 2>/dev/null || true)" ]]; then
            umount "${target}/${sub}" 2>/dev/null || umount -lf "${target}/${sub}" 2>/dev/null || true
        fi
    done
}

mount_chroot_fs() {
    local target="$1"
    mkdir -p "${target}/dev" "${target}/dev/pts" "${target}/proc" "${target}/sys" "${target}/run"
    mountpoint -q "${target}/dev" || mount --bind /dev "${target}/dev"
    mountpoint -q "${target}/dev/pts" || mount --bind /dev/pts "${target}/dev/pts"
    mountpoint -q "${target}/proc" || mount -t proc proc "${target}/proc"
    mountpoint -q "${target}/sys" || mount -t sysfs sysfs "${target}/sys"
    mountpoint -q "${target}/run" || mount -t tmpfs tmpfs "${target}/run"
}

umount_image() {
    unmount_tree "$image_mnt"
    if mountpoint -q "$image_mnt" 2>/dev/null || [[ -n "$(findmnt -n "$image_mnt" 2>/dev/null || true)" ]]; then
        umount "$image_mnt" 2>/dev/null || umount -lf "$image_mnt" 2>/dev/null || true
    fi
}

cleanup_all() {
    unmount_tree "$rootfs_dir"
    umount_image
}
trap cleanup_all EXIT INT TERM

mount_image() {
    local image_path
    image_path="$(find "$image_dir" -maxdepth 1 -type d | grep -E "/pipa-${os_release}-(gnome|tty)-[0-9]{8}-${release_type}-[0-9]+$" | sort | tail -1 || true)"
    [[ -n "$image_path" ]] || { echo "Image not found in $image_dir" >&2; exit 1; }
    mkdir -p "$image_mnt"
    if ! mountpoint -q "$image_mnt" 2>/dev/null; then
        mount -o loop "${image_path}/root.img" "$image_mnt"
    fi
}

if [[ "$de_name" == "mount" ]]; then
    trap - EXIT INT TERM
    mount_image
    exit 0
elif [[ "$de_name" == "umount" ]] || [[ "$de_name" == "unmount" ]]; then
    trap - EXIT INT TERM
    umount_image
    exit 0
fi

mkdir -p "$image_mnt" "$image_dir/$image_name"

configure_apt_repos() {
    echo "### Configuring Ubuntu ${ubuntu_ver} (${ubuntu_codename}) and Mozilla APT repositories"
    rm -f "${rootfs_dir}/etc/apt/sources.list"
    mkdir -p "${rootfs_dir}/etc/apt/sources.list.d" "${rootfs_dir}/etc/apt/keyrings" "${rootfs_dir}/etc/apt/preferences.d"

    cat > "${rootfs_dir}/etc/apt/sources.list.d/ubuntu.sources" <<EOF
Types: deb
URIs: ${ubuntu_mirror}
Suites: ${ubuntu_codename} ${ubuntu_codename}-updates ${ubuntu_codename}-security ${ubuntu_codename}-backports
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF

    local key_tmp
    key_tmp="$(mktemp)"
    curl -fsSL "https://packages.mozilla.org/apt/repo-signing-key.gpg" -o "$key_tmp"
    if grep -q "BEGIN PGP PUBLIC KEY BLOCK" "$key_tmp"; then
        gpg --dearmor --yes -o "${rootfs_dir}/etc/apt/keyrings/packages.mozilla.org.gpg" "$key_tmp"
    else
        cp "$key_tmp" "${rootfs_dir}/etc/apt/keyrings/packages.mozilla.org.gpg"
    fi
    rm -f "$key_tmp"
    chmod 644 "${rootfs_dir}/etc/apt/keyrings/packages.mozilla.org.gpg"

    cat > "${rootfs_dir}/etc/apt/sources.list.d/mozilla.list" <<'EOF'
deb [signed-by=/etc/apt/keyrings/packages.mozilla.org.gpg] https://packages.mozilla.org/apt mozilla main
EOF

    cat > "${rootfs_dir}/etc/apt/preferences.d/mozilla" <<'EOF'
Package: firefox*
Pin: origin packages.mozilla.org
Pin-Priority: 1000
EOF

    if [[ -f "${skel_dir}/etc/apt/apt.conf.d/10-pipa-apt.conf" ]]; then
        mkdir -p "${rootfs_dir}/etc/apt/apt.conf.d"
        cp "${skel_dir}/etc/apt/apt.conf.d/10-pipa-apt.conf" "${rootfs_dir}/etc/apt/apt.conf.d/10-pipa-apt.conf"
    fi
}

create_rootfs() {
    unmount_tree "$rootfs_dir"
    umount_image
    rm -rf "$rootfs_dir"
    mkdir -p "$rootfs_dir"

    echo "### Bootstrapping Ubuntu ${ubuntu_ver} (${ubuntu_codename}) arm64 via mmdebstrap"
    mmdebstrap \
        --arch=arm64 \
        --variant=minbase \
        --components="main,universe,restricted,multiverse" \
        --include="apt,ca-certificates,gnupg,curl,systemd-sysv,systemd-resolved,sudo,locales,dbus,udev" \
        "$ubuntu_codename" \
        "$rootfs_dir" \
        "$ubuntu_mirror"

    # Prevent dpkg/postinst from attempting to start services inside chroot
    cat > "${rootfs_dir}/usr/sbin/policy-rc.d" <<'EOF'
#!/bin/sh
exit 101
EOF
    chmod +x "${rootfs_dir}/usr/sbin/policy-rc.d"

    configure_apt_repos

    mount_chroot_fs "$rootfs_dir"
    rm -f "${rootfs_dir}/etc/resolv.conf"
    cat > "${rootfs_dir}/etc/resolv.conf" <<'EOF'
nameserver 1.1.1.1
nameserver 8.8.8.8
EOF

    # Ensure qemu-aarch64-static is available inside chroot if running under user-mode emulation
    if [[ "$(uname -m)" != "aarch64" ]] && command -v qemu-aarch64-static >/dev/null 2>&1; then
        mkdir -p "${rootfs_dir}/usr/bin"
        cp -f "$(command -v qemu-aarch64-static)" "${rootfs_dir}/usr/bin/qemu-aarch64-static"
    fi

    echo "### Installing core and hardware packages inside chroot"
    chroot "$rootfs_dir" /usr/bin/env DEBIAN_FRONTEND=noninteractive apt-get update

    local core_pkgs=(
        systemd-sysv
        systemd-resolved
        sudo
        locales
        network-manager
        openssh-server
        bluez
        wpasupplicant
        wireless-regdb
        rfkill
        iw
        chrony
        zram-tools
        tuned
        tuned-ppd
        protection-domain-mapper
        rmtfs
        tqftpserv
        qrtr-tools
        qbootctl
        mkbootimg
        initramfs-tools
        e2fsprogs
        dosfstools
        cloud-guest-utils
        udev
        dbus
        polkitd
        pkexec
        dconf-cli
        libglib2.0-bin
        desktop-file-utils
        shared-mime-info
        usbutils
        pciutils
        kmod
        iproute2
        iputils-ping
        plymouth
        plymouth-themes
        bash-completion
        python3
        btop
        fastfetch
        fish
        nano
        vim
        git
        curl
        wget
        unzip
        xz-utils
        zstd
    )

    chroot "$rootfs_dir" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
        apt-get install -y --no-install-recommends "${core_pkgs[@]}"

    # Install Qualcomm Wi-Fi (QCA6390 ath11k), Bluetooth (btqca), and Adreno A650 GPU firmware
    local fw_pkgs=()
    if chroot "$rootfs_dir" apt-cache show linux-firmware-qualcomm-wireless >/dev/null 2>&1; then
        fw_pkgs+=(linux-firmware-qualcomm-wireless)
    fi
    if chroot "$rootfs_dir" apt-cache show linux-firmware-qualcomm-graphics >/dev/null 2>&1; then
        fw_pkgs+=(linux-firmware-qualcomm-graphics)
    fi
    if chroot "$rootfs_dir" apt-cache show linux-firmware-qualcomm-misc >/dev/null 2>&1; then
        fw_pkgs+=(linux-firmware-qualcomm-misc)
    fi
    if [[ ${#fw_pkgs[@]} -eq 0 ]]; then
        fw_pkgs+=(linux-firmware)
    fi
    echo "### Installing firmware packages: ${fw_pkgs[*]}"
    chroot "$rootfs_dir" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
        apt-get install -y --no-install-recommends "${fw_pkgs[@]}"

    if [[ "$profile" == "gnome" ]]; then
        echo "### Installing GNOME 50 desktop stack inside chroot"
        local img_viewer="loupe"
        local doc_viewer="papers"
        local term_app="ptyxis"

        chroot "$rootfs_dir" apt-cache show loupe >/dev/null 2>&1 || img_viewer="eog"
        chroot "$rootfs_dir" apt-cache show papers >/dev/null 2>&1 || doc_viewer="evince"
        chroot "$rootfs_dir" apt-cache show ptyxis >/dev/null 2>&1 || term_app="gnome-terminal"

        local gnome_pkgs=(
            ubuntu-session
            gnome-shell
            gdm3
            gnome-control-center
            gnome-settings-daemon
            nautilus
            gnome-software
            gnome-software-plugin-flatpak
            flatpak
            gnome-snapshot
            gnome-text-editor
            gnome-calculator
            gnome-tweaks
            gnome-system-monitor
            gnome-clocks
            "$img_viewer"
            "$doc_viewer"
            "$term_app"
            xdg-desktop-portal-gnome
            xdg-desktop-portal-gtk
            xdg-user-dirs
            xdg-user-dirs-gtk
            gnome-shell-extension-appindicator
            gnome-shell-extension-ubuntu-dock
            gnome-shell-extension-manager
            gnome-browser-connector
            ubuntu-settings
            yaru-theme-gtk
            yaru-theme-icon
            yaru-theme-sound
            dmz-cursor-theme
            gnome-session-canberra
            file-roller
            apt-config-icons
            apt-config-icons-hidpi
            mesa-vulkan-drivers
            libegl-mesa0
            libgl1-mesa-dri
            libglx-mesa0
            libgbm1
            libgles2
            pipewire-audio
            wireplumber
            pipewire-libcamera
            gstreamer1.0-libav
            gstreamer1.0-plugins-good
            gstreamer1.0-plugins-bad
            gstreamer1.0-plugins-ugly
            gstreamer1.0-vaapi
            ffmpeg
            ibus
            ibus-gtk3
            ibus-gtk4
            zenity
            python3-gi
            gir1.2-gtk-4.0
            gir1.2-adw-1
            gir1.2-gio-2.0
            libnotify-bin
            fonts-cantarell
            fonts-ubuntu
            fonts-liberation
            fonts-dejavu
            fonts-freefont-ttf
            fonts-noto-core
            fonts-noto-ui-core
            fonts-noto-cjk
            fonts-noto-color-emoji
            fonts-beng
            fonts-crosextra-carlito
            fonts-crosextra-caladea
            firefox
        )

        chroot "$rootfs_dir" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
            apt-get install -y "${gnome_pkgs[@]}"
    fi

    # Install local Pipa .debs (linux-image-pipa, patched libcamera, iio-sensor-proxy, firmware, hooks, etc.)
    shopt -s nullglob
    local local_debs=("${local_debs_dir}/"*.deb)
    shopt -u nullglob
    if [[ ${#local_debs[@]} -gt 0 ]]; then
        shopt -s nullglob
        local v4l2_debs=("${local_debs_dir}/"libcamera-v4l2_*.deb)
        shopt -u nullglob

        local install_debs=()
        local chroot_debs=()
        local deb_file deb_base pkg_name
        for deb_file in "${local_debs[@]}"; do
            deb_base="$(basename "$deb_file")"
            # libcamera-tools depends strictly on libcamera-v4l2 (= <ver>); skip if absent
            if [[ "$deb_base" == libcamera-tools_*.deb ]] && [[ ${#v4l2_debs[@]} -eq 0 ]]; then
                echo "WARNING: Skipping ${deb_base} because libcamera-v4l2 is not present" >&2
                continue
            fi
            install_debs+=("$deb_file")
            chroot_debs+=("/tmp/local-debs/${deb_base}")
        done

        echo "### Installing ${#install_debs[@]} local .deb package(s)"
        mkdir -p "${rootfs_dir}/tmp/local-debs"
        cp -a "${install_debs[@]}" "${rootfs_dir}/tmp/local-debs/"

        chroot "$rootfs_dir" /usr/bin/env DEBIAN_FRONTEND=noninteractive \
            apt-get install -y --allow-downgrades --no-install-recommends \
            -o Dpkg::Options::="--force-overwrite" \
            -o Dpkg::Options::="--force-confdef" \
            -o Dpkg::Options::="--force-confold" \
            "${chroot_debs[@]}"

        local hold_pkgs=()
        for deb_file in "${install_debs[@]}"; do
            pkg_name="$(dpkg-deb -f "$deb_file" Package 2>/dev/null || true)"
            [[ -n "$pkg_name" ]] && hold_pkgs+=("$pkg_name")
        done
        if [[ ${#hold_pkgs[@]} -gt 0 ]]; then
            chroot "$rootfs_dir" apt-mark hold "${hold_pkgs[@]}" || true
        fi
        rm -rf "${rootfs_dir}/tmp/local-debs"
    else
        echo "WARNING: No .deb packages found in ${local_debs_dir}" >&2
    fi

    echo "### Configuring locales"
    if [[ -f "${rootfs_dir}/etc/locale.gen" ]]; then
        sed -i 's/^# *\(en_US\.UTF-8 UTF-8\)/\1/' "${rootfs_dir}/etc/locale.gen"
    else
        echo "en_US.UTF-8 UTF-8" > "${rootfs_dir}/etc/locale.gen"
    fi
    chroot "$rootfs_dir" locale-gen en_US.UTF-8
    chroot "$rootfs_dir" update-locale LANG=en_US.UTF-8

    rm -f "${rootfs_dir}/usr/sbin/policy-rc.d"
    chroot "$rootfs_dir" apt-get clean
    unmount_tree "$rootfs_dir"
}

make_image() {
    umount_image
    echo "## Making image ${image_name}"

    if [[ -d "$skel_dir" ]]; then
        echo "### Applying rootfs.skeleton overlay"
        rsync -a --no-owner --no-group "${skel_dir}/" "${rootfs_dir}/"
    fi

    echo "### Cleaning caches inside rootfs"
    rm -rf "${rootfs_dir}/var/cache/apt/archives/"*.deb
    rm -rf "${rootfs_dir}/tmp/"*

    echo "### Calculating root image size"
    local size
    size="$(du -m -s --exclude="${rootfs_dir}/boot" "$rootfs_dir" | awk '{print $1}')"
    size="${size%M}"
    echo "### Root Image size: ${size} MiB"
    size=$((size + (size / 8) + 512))
    echo "### Root Padded size: ${size} MiB"
    truncate -s "${size}M" "${image_dir}/${image_name}/root.img"

    echo "### Creating rootfs ext4 filesystem on root.img"
    # Disable orphan_file/metadata_csum_seed so Android 4.19 kernels can also mount ext4 rw for firstboot provisioning
    MKE2FS_DEVICE_PHYS_SECTSIZE=4096 MKE2FS_DEVICE_SECTSIZE=4096 \
        mkfs.ext4 -O ^orphan_file,^metadata_csum_seed -U "$ROOTFS_UUID" -L 'ubuntu_pipa' "${image_dir}/${image_name}/root.img"

    echo "### Loop mounting root.img"
    mount -o loop "${image_dir}/${image_name}/root.img" "$image_mnt"

    echo "### Copying files into root.img"
    rsync -aHAX \
        --exclude '/tmp/*' \
        --exclude '/boot/efi' \
        --exclude '/efi' \
        --exclude '/dev/*' \
        --exclude '/proc/*' \
        --exclude '/sys/*' \
        --exclude '/run/*' \
        "${rootfs_dir}/" "${image_mnt}/"

    mount_chroot_fs "$image_mnt"

    echo "### Setting UUID for rootfs partition in /etc/fstab and /etc/cmdline"
    sed -i "s/ROOTFS_UUID_PLACEHOLDER/${ROOTFS_UUID}/g" "${image_mnt}/etc/fstab"
    sed -i "s/ROOTFS_UUID_PLACEHOLDER/${ROOTFS_UUID}/g" "${image_mnt}/etc/cmdline"

    # Replace resolv.conf symlink with static DNS during chroot work
    rm -f "${image_mnt}/etc/resolv.conf"
    echo "nameserver 1.1.1.1" > "${image_mnt}/etc/resolv.conf"

    echo "### Generating Android boot image via zz-pipa-android-boot"
    local kernel_path kernel_ver kernel_image
    kernel_path="$(chroot "$image_mnt" bash -c 'find /lib/modules/* -maxdepth 0 -type d 2>/dev/null | sort -V | tail -n 1' || true)"
    [[ -n "$kernel_path" ]] || { echo "ERROR: no kernel modules found in /lib/modules" >&2; exit 1; }
    kernel_ver="$(basename "$kernel_path")"

    if [[ -f "${image_mnt}/boot/vmlinuz-${kernel_ver}" ]]; then
        kernel_image="/boot/vmlinuz-${kernel_ver}"
    elif [[ -f "${image_mnt}${kernel_path}/vmlinuz" ]]; then
        kernel_image="${kernel_path}/vmlinuz"
    elif [[ -f "${image_mnt}/boot/Image-${kernel_ver}" ]]; then
        kernel_image="/boot/Image-${kernel_ver}"
    else
        echo "ERROR: could not locate kernel image for ${kernel_ver}" >&2
        exit 1
    fi

    if [[ -s "${image_mnt}/boot/initrd.img-${kernel_ver}" ]]; then
        chroot "$image_mnt" update-initramfs -u -k "$kernel_ver"
    else
        chroot "$image_mnt" update-initramfs -c -k "$kernel_ver"
    fi

    if [[ -x "${image_mnt}/etc/kernel/postinst.d/zz-pipa-android-boot" ]]; then
        chroot "$image_mnt" /etc/kernel/postinst.d/zz-pipa-android-boot "$kernel_ver" "$kernel_image"
    else
        echo "ERROR: /etc/kernel/postinst.d/zz-pipa-android-boot not found or not executable" >&2
        exit 1
    fi

    echo "### Enabling system services"
    local svc
    for svc in \
        NetworkManager.service \
        NetworkManager-dispatcher.service \
        ssh.service \
        systemd-resolved.service \
        chrony.service \
        bluetooth.service \
        pd-mapper.service \
        tqftpserv.service \
        qrtr-ns.service \
        qbootctl.service \
        bootmac-bluetooth.service \
        zramswap.service \
        tuned.service \
        tuned-ppd.service \
        serial-getty@ttyGS0.service \
        pipa-firstboot.service \
        pipa-charge.service \
        pipa-dt2w-wake.service \
        pipa-uclampd.service \
        pipa-sensor-sync.service \
        pipa-proxifierd.service \
        pipa-ota-update.timer; do
        chroot "$image_mnt" systemctl enable "$svc" || true
    done

    echo "### Setting default systemd target"
    if [[ -n "$profile" ]]; then
        chroot "$image_mnt" systemctl set-default graphical.target
    else
        chroot "$image_mnt" systemctl set-default multi-user.target
    fi

    echo "### Enabling Desktop services"
    if [[ "$profile" == "gnome" ]]; then
        chroot "$image_mnt" systemctl enable gdm3.service || chroot "$image_mnt" systemctl enable gdm.service || true
        chroot "$image_mnt" systemctl enable iio-sensor-proxy.service || true
        chroot "$image_mnt" systemctl enable hexagonrpcd-sdsp.service || true
        chroot "$image_mnt" systemctl --global enable pipa-refresh.service || true
    fi

    echo "### Disabling systemd-firstboot"
    rm -f "${image_mnt}/usr/lib/systemd/system/sysinit.target.wants/systemd-firstboot.service" \
          "${image_mnt}/lib/systemd/system/sysinit.target.wants/systemd-firstboot.service"

    echo "### Setting permissions & configuring GDM greeter"
    if [[ -d "${image_mnt}/etc/skel" ]]; then
        chroot "$image_mnt" find /etc/skel -type d -exec chmod 755 {} \;
        chroot "$image_mnt" find /etc/skel -type f -exec chmod 644 {} \;
    fi

    local gdm_user="" gdm_home=""
    for candidate in Debian-gdm gdm; do
        if chroot "$image_mnt" id "$candidate" >/dev/null 2>&1; then
            gdm_user="$candidate"
            break
        fi
    done
    if [[ -n "$gdm_user" ]]; then
        gdm_home="$(chroot "$image_mnt" getent passwd "$gdm_user" | cut -d: -f6 || true)"
        if [[ -n "$gdm_home" ]]; then
            mkdir -p "${image_mnt}${gdm_home}/.config"
            if [[ -f "${image_mnt}/var/lib/gdm/.config/monitors.xml" ]] && [[ ! -f "${image_mnt}${gdm_home}/.config/monitors.xml" ]]; then
                cp "${image_mnt}/var/lib/gdm/.config/monitors.xml" "${image_mnt}${gdm_home}/.config/monitors.xml"
            elif [[ -f "${image_mnt}/etc/skel/.config/monitors.xml" ]] && [[ ! -f "${image_mnt}${gdm_home}/.config/monitors.xml" ]]; then
                cp "${image_mnt}/etc/skel/.config/monitors.xml" "${image_mnt}${gdm_home}/.config/monitors.xml"
            fi
            chroot "$image_mnt" find "$gdm_home" -type d -exec chmod 755 {} \;
            chroot "$image_mnt" find "$gdm_home" -type f -exec chmod 644 {} \;
            chroot "$image_mnt" chown -R "${gdm_user}:${gdm_user}" "$gdm_home"
        fi
        if [[ "$gdm_home" != "/var/lib/gdm" ]] && [[ -d "${image_mnt}/var/lib/gdm" ]]; then
            rm -rf "${image_mnt}/var/lib/gdm"
        fi
    fi

    # Fallback monitors.xml for GNOME 50 dynamic gdm-greeter sessions
    if [[ -f "${image_mnt}/etc/skel/.config/monitors.xml" ]]; then
        mkdir -p "${image_mnt}/etc/xdg"
        cp "${image_mnt}/etc/skel/.config/monitors.xml" "${image_mnt}/etc/xdg/monitors.xml"
        chmod 0644 "${image_mnt}/etc/xdg/monitors.xml"
    fi

    echo "### Creating default user (user / 147147) and setting fish shell"
    chroot "$image_mnt" bash -c 'getent group wheel >/dev/null 2>&1 || groupadd -r wheel'
    if ! chroot "$image_mnt" id user >/dev/null 2>&1; then
        chroot "$image_mnt" useradd -m -G sudo,wheel,audio,video,plugdev,render,input -s /bin/bash user
    else
        chroot "$image_mnt" usermod -aG sudo,wheel,audio,video,plugdev,render,input user
    fi
    echo 'user:147147' | chroot "$image_mnt" chpasswd
    echo 'root:ubuntu' | chroot "$image_mnt" chpasswd
    if chroot "$image_mnt" test -x /usr/bin/fish; then
        chroot "$image_mnt" chsh -s /usr/bin/fish user
    elif chroot "$image_mnt" test -x /bin/fish; then
        chroot "$image_mnt" chsh -s /bin/fish user
    fi

    local binf
    for binf in "${image_mnt}/usr/local/bin/pipa-"*; do
        [[ -f "$binf" ]] && chmod 0755 "$binf"
    done
    local dispf
    for dispf in "${image_mnt}/etc/NetworkManager/dispatcher.d/"*; do
        [[ -f "$dispf" ]] && chmod 0755 "$dispf" && chown root:root "$dispf"
    done

    # Seed writable sensor registry directory for hexagonrpcd/SLPI accelerometer & ALS discovery
    if [[ -d "${image_mnt}/usr/share/qcom/sm8250/Xiaomi/pipa/sensors" ]]; then
        mkdir -p "${image_mnt}/mnt/vendor/persist/sensors/registry/registry"
        cp -rn "${image_mnt}/usr/share/qcom/sm8250/Xiaomi/pipa/sensors/." "${image_mnt}/mnt/vendor/persist/sensors/" 2>/dev/null || true
        if chroot "$image_mnt" id fastrpc >/dev/null 2>&1; then
            chroot "$image_mnt" chown -R fastrpc:fastrpc /mnt/vendor/persist/sensors
        fi
    fi

    # Compile GNOME Shell extension GSettings schemas
    local ext_schema_dir
    for ext_schema_dir in "${image_mnt}"/usr/share/gnome-shell/extensions/*/schemas; do
        if [[ -d "$ext_schema_dir" ]] && compgen -G "${ext_schema_dir}/*.gschema.xml" >/dev/null; then
            chroot "$image_mnt" glib-compile-schemas "${ext_schema_dir#${image_mnt}}" || true
        fi
    done

    # Ensure dconf profiles load system-db:local and compile local dconf overrides
    mkdir -p "${image_mnt}/etc/dconf/profile"
    if [[ ! -f "${image_mnt}/etc/dconf/profile/user" ]]; then
        cat > "${image_mnt}/etc/dconf/profile/user" <<'EOF'
user-db:user
system-db:local
EOF
    elif ! grep -q '^system-db:local$' "${image_mnt}/etc/dconf/profile/user"; then
        echo 'system-db:local' >> "${image_mnt}/etc/dconf/profile/user"
    fi
    if [[ -f "${image_mnt}/etc/dconf/profile/ubuntu" ]] && ! grep -q '^system-db:local$' "${image_mnt}/etc/dconf/profile/ubuntu"; then
        awk '
            /^user-db:user$/ && !done { print; print "system-db:local"; done=1; next }
            { print }
            END { if (!done) print "system-db:local" }
        ' "${image_mnt}/etc/dconf/profile/ubuntu" > "${image_mnt}/etc/dconf/profile/ubuntu.tmp" && \
            mv "${image_mnt}/etc/dconf/profile/ubuntu.tmp" "${image_mnt}/etc/dconf/profile/ubuntu"
    fi
    chroot "$image_mnt" dconf update || true

    echo "### Post-install cleanup"
    rm -rf "${image_mnt}/boot/lost+found"
    rm -f "${image_mnt}/var/lib/systemd/random-seed"
    printf 'uninitialized\n' > "${image_mnt}/etc/machine-id"
    rm -f "${image_mnt}/etc/resolv.conf"
    chroot "$image_mnt" ln -s ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf

    if [[ "$(uname -m)" != "aarch64" ]] && [[ -f "${image_mnt}/usr/bin/qemu-aarch64-static" ]]; then
        rm -f "${image_mnt}/usr/bin/qemu-aarch64-static"
    fi

    echo "### Copying Android boot image"
    local boot_img
    boot_img="$(find "${image_mnt}/boot" -maxdepth 1 -type f -name 'boot-*.img' | sort -V | tail -n 1 || true)"
    if [[ -z "$boot_img" ]]; then
        boot_img="$(find "${image_mnt}/boot" -maxdepth 1 -type f -name 'boot*.img' | sort -V | tail -n 1 || true)"
    fi
    [[ -n "$boot_img" && -s "$boot_img" ]] || { echo "ERROR: /boot/boot-*.img not found in rootfs" >&2; exit 1; }
    cp "$boot_img" "${image_dir}/${image_name}/boot.img"

    echo "### Unmounting rootfs"
    umount_image
    sync

    echo "### Packaging ${image_name}.zip"
    rm -f "${image_dir}/${image_name}.zip"
    pushd "${image_dir}/${image_name}" >/dev/null
    zip -r "../${image_name}.zip" .
    popd >/dev/null

    echo "### Done: ${image_dir}/${image_name}.zip"
}

create_rootfs
make_image
