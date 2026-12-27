#!/usr/bin/env bash
set -euo pipefail

SKEL_DIR="${1:-rootfs.skeleton}"
OUT_TAR="${2:-out/pipa-ota-overlay.tar.gz}"

mkdir -p "$(dirname "$OUT_TAR")"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

copy_tree() {
  local rel="$1"
  if [ -e "${SKEL_DIR}/${rel}" ]; then
    mkdir -p "${stage}/$(dirname "$rel")"
    cp -a "${SKEL_DIR}/${rel}" "${stage}/${rel}"
  fi
}

# Only copy live-updatable system tweaks — never identity/boot-partition/apt/gdm/skel files
# (etc/fstab, etc/cmdline, etc/machine-id, etc/hostname, etc/skel, var/lib/gdm*, etc/gdm*, etc/apt/sources*).
for rel in \
  "usr/share/gnome-shell/extensions/pipa-controls@pipa.linux" \
  "usr/share/gnome-shell/extensions/pipa-lockscreen-osk@pipa.linux" \
  "usr/share/gnome-shell/extensions/screen-rotate@shyzus.github.io" \
  "usr/share/gnome-shell/extensions/gjsosk@vishram1123.com" \
  "usr/share/gdm/dconf/95-pipa-settings" \
  "usr/share/applications" \
  "usr/share/icons" \
  "etc/gtk-4.0" \
  "etc/xdg/monitors.xml" \
  "etc/kernel/postinst.d/zz-pipa-android-boot" \
  "etc/kernel/install.d/99-android-boot.install" \
  "etc/udev/rules.d" \
  "etc/sysctl.d" \
  "etc/tmpfiles.d" \
  "etc/systemd/system" \
  "etc/systemd/user" \
  "etc/dconf/db/local.d" \
  "etc/pipewire/pipewire.conf.d" \
  "etc/wireplumber/wireplumber.conf.d" \
  "etc/libinput" \
  "etc/firefox/policies" \
  "etc/polkit-1/rules.d" \
  "etc/chrony/conf.d" \
  "etc/chrony/sources.d" \
  "etc/NetworkManager/conf.d" \
  "etc/NetworkManager/dispatcher.d" \
  "etc/ssh/sshd_config.d" \
  "etc/default/zramswap" \
  "etc/pipa"; do
  copy_tree "$rel"
done

if [ -d "${SKEL_DIR}/usr/local/bin" ]; then
  mkdir -p "${stage}/usr/local/bin"
  for f in "${SKEL_DIR}/usr/local/bin/"*; do
    [ -f "$f" ] || continue
    base="$(basename "$f")"
    install -m 0755 "$f" "${stage}/usr/local/bin/${base}"
  done
fi

for hook in \
  "${stage}/etc/kernel/postinst.d/zz-pipa-android-boot" \
  "${stage}/etc/kernel/install.d/99-android-boot.install" \
  "${stage}/etc/NetworkManager/dispatcher.d/"*; do
  if [ -f "$hook" ]; then
    chmod 0755 "$hook"
  fi
done

# Defense-in-depth: strip any excluded identity/session/repo paths and __pycache__
rm -rf \
  "${stage}/etc/fstab" \
  "${stage}/etc/cmdline" \
  "${stage}/etc/machine-id" \
  "${stage}/etc/hostname" \
  "${stage}/etc/skel" \
  "${stage}"/var/lib/gdm* \
  "${stage}"/etc/gdm* \
  "${stage}"/etc/apt/sources*
find "$stage" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$stage" -type d -exec chmod 0755 {} +

tar -C "$stage" --owner=0 --group=0 --numeric-owner -czf "$OUT_TAR" .
ls -lh "$OUT_TAR"
