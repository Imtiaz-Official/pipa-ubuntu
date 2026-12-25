<div align="center">

<h1>Ubuntu 26.04 GNOME · Xiaomi Pad 6 (<code>pipa</code>)</h1>

<p>Mainline Ubuntu 26.04 (arm64 GNOME Wayland), patched <code>libcamera</code> SoftISP, SM8250 U-Boot, and Android Dual-Boot Suite.</p>

<p>
  <a href="https://ubuntu.com/"><img src="https://img.shields.io/badge/Ubuntu-26.04%20arm64-E95420?style=flat-square&logo=ubuntu&logoColor=white&labelColor=161b22" alt="Ubuntu 26.04" /></a>
  <a href="https://github.com/Imtiaz-Official/pipa-fedora-packages"><img src="https://img.shields.io/badge/Kernel-7.1.7--pipa-2ea44f?style=flat-square&logo=linux&logoColor=white&labelColor=161b22" alt="Kernel 7.1.7" /></a>
  <a href="https://github.com/Imtiaz-Official/pipa-ubuntu/releases"><img src="https://img.shields.io/github/v/release/Imtiaz-Official/pipa-ubuntu?include_prereleases&style=flat-square&label=Release&color=8957e5&labelColor=161b22" alt="Release" /></a>
  <a href="https://github.com/Imtiaz-Official/pipa-ubuntu/releases"><img src="https://img.shields.io/github/downloads/Imtiaz-Official/pipa-ubuntu/total?style=flat-square&label=Downloads&color=30363d&labelColor=161b22" alt="Downloads" /></a>
  <a href="https://rr1111.github.io/pipa-linux-wiki"><img src="https://img.shields.io/badge/Wiki-pipa--linux-58a6ff?style=flat-square&labelColor=161b22" alt="Wiki" /></a>
</p>

<p>
  <a href="#quick-start-dual-boot">Quick Start</a> ·
  <a href="#ota-updates">OTA Updates</a> ·
  <a href="#hardware-status">Hardware Status</a> ·
  <a href="./dualboot-apk/README.md">DualBoot APK</a> ·
  <a href="https://github.com/Imtiaz-Official/pipa-fedora-packages">Package Sources</a>
</p>

</div>

---

> Adapted from [`Imtiaz-Official/pipa-fedora-builder-45`](https://github.com/Imtiaz-Official/pipa-fedora-builder-45) (forked from [`rr1111/pipa-fedora-builder-43`](https://github.com/rr1111/pipa-fedora-builder-43) / [`timoxa0/pipa-fedora-builder`](https://github.com/timoxa0/pipa-fedora-builder)) and maintained by **[Imtiaz-Official](https://github.com/Imtiaz-Official)**.

### What's Inside

- **Hardware-Verified Ubuntu 26.04 GNOME (`arm64`)** — Native `ubuntu:26.04` rootfs with GNOME Wayland, patched `libcamera` SoftISP on Adreno `FD650`, `cma=384M` camera memory tuning, Wayland OSK (`ibus`), GDM rotation/scaling defaults, and `ssc-accel` auto-rotation.
- **Patched `kernel-pipa` (`7.1.7`) & `.deb` Packaging** — Rear `ov13b10` & front `hi846` cameras, 9.5V PPS (`sc8551`) fast-charging DTOs, and `pipa-sensors` built cleanly into `.deb` packages alongside support packages (`pipa-sound-conf`, `pipa-sensor-restart`, `pipa-kernel-flasher-hook`, and patched `libcamera`).
- **1-Click PC Dual-Boot Wizard (`PipaDualBoot-Installer.zip` & Studio v2.0)** — Native Tauri v2 + Rust desktop utility (`Windows` / `Linux`) and zero-TWRP RAM-only installer boot (`pipa-installer-boot.img`) for automatic PC backups (`gpt_sda.bin`, `boot_a.img`, `dtbo_a.img`), visual storage split, flashing Slot B, and first-boot Ubuntu provisioning.
- **`PipaDualBootSwitcher.apk` (`io.pipa.dualboot`)** — Rooted Android companion with a live **Partition Calculator**, **First-Boot Provisioner** (username, password, hostname, Wi-Fi), **Slot B Flasher**, `boot_a`/`dtbo_a` backup, and Quick Settings tile.
- **Mainline `u-boot-pipa.img`** — SM8250 `pipa` U-Boot (`TEXT_BASE=0x80000000`), UFS support, simple-framebuffer display, and Volume-button `bootmenu`.
- **Safe Rolling OTA (`ota-latest`)** — Automated GitHub Releases OTA channel publishing `.deb` packages + `pipa-ota-overlay.tar.gz` + `ota-manifest.json` without touching `fstab`, `cmdline`, `machine-id`, `hostname`, or user data.

---

### Hardware Status

| Subsystem | Status | Notes |
| :--- | :---: | :--- |
| Display (`1800×2880 @ 120 Hz`) | ✅ | `msm_dpu` + GNOME Wayland rotation & fractional scaling |
| GPU & Video (`Adreno 650`) | ✅ | Mesa `FD650` (OpenGL ES 3.2) + Iris V4L2 enc/dec |
| Touch, Pen & OSK | ✅ | `NVTCapacitiveTouchScreen` + `NVTCapacitivePen` + `ibus` OSK |
| Speakers & Microphones | ✅ | Quad `aw88261` + `wcd938x` mics (`alsa-ucm-conf` / `pipa-sound-conf`) |
| Wi-Fi & Bluetooth | ✅ | QCA6390 `ath11k_pci` (2.4/5 GHz) + UART `hci0` |
| Rear Camera (`ov13b10`) | ✅ | `~30 fps` via `FD650` SoftISP (`cma=384M`) |
| Front Camera (`hi846`) | ✅ | `~24 fps` via `FD650` SoftISP (`cma=384M`) |
| Auto-Rotation & Light Sensor | ✅ | `hexagonrpcd-sdsp` + `iio-sensor-proxy` (`ssc-accel`, `tcs3701`) |
| Charging & Battery | ✅ | `upower` + USB-C `PD` / `PD_PPS` fast charging |
| UFS & Sleep | ✅ | UFS 3.1 + `pipa-sensor-restart` resume hook |

---

### Quick Start (Dual-Boot)

> [!NOTE]
> Back up `boot_a.img` and `dtbo_a.img` first and **disable Android OTA updates** so OTAs do not overwrite Slot B.

1. **Recommended (1-Click GUI / CLI Wizard):** Download **`PipaDualBootStudio`** or **`PipaDualBoot-Installer.zip`** from [Releases](https://github.com/Imtiaz-Official/pipa-ubuntu/releases), unzip, and run **`install-dualboot.bat`** (Windows) or **`./install-dualboot.sh`** (Linux/macOS). Point it to an already-downloaded Ubuntu release archive (`pipa-ubuntu-26.04-gnome-*.zip` / `.tar.zst`) or let it auto-download the latest release — it handles PC backups, zero-TWRP repartitioning, flashing Slot B, and Ubuntu account/Wi-Fi setup.
2. **Manual / In-App Alternative:** Install **`PipaDualBootSwitcher.apk`**, back up `boot_a` + `dtbo_a` to PC, repartition `userdata` + `linux`, and flash `pipa-ubuntu-26.04-gnome-*.zip` in-app or via Fastboot:
   ```bash
   fastboot flash boot_b boot.img
   fastboot flash linux root.img
   fastboot erase dtbo_b
   fastboot set_active b
   fastboot reboot
   ```

---

### OTA Updates

The CI pipeline maintains a rolling `ota-latest` prerelease with:
- `pipa-ota-overlay.tar.gz` — live-updatable system tweaks from [`rootfs.skeleton`](./rootfs.skeleton) (excluding `etc/fstab`, `etc/cmdline`, `etc/machine-id`, `etc/hostname`, `etc/skel`, `var/lib/gdm*`, `etc/gdm*`, and `etc/apt/sources*`)
- `*.deb` — latest `linux-image-*` / `linux-headers-*`, `pipa-*`, and patched `libcamera` packages
- `ota-manifest.json` & `SHA256SUMS.txt` — SHA-256 verified metadata consumed by `pipa-ota-update`

Check or apply updates on the tablet:
```bash
pipa-ota-update status
pipa-ota-update check
sudo pipa-ota-update apply
```

---

### CI Workflows

- **[`.github/workflows/build-ubuntu-dualboot.yml`](./.github/workflows/build-ubuntu-dualboot.yml)** — Full native ARM64 (`ubuntu-24.04-arm`) + desktop matrix build for kernel `.deb`s, pipa support `.deb`s, patched `libcamera` `.deb`s, `u-boot-pipa.img`, `PipaDualBootSwitcher.apk`, `pipa-installer-boot.img` + `PipaDualBoot-Installer.zip`, Pipa Dual-Boot Studio, and the Ubuntu GNOME image, publishing both `u<ver>-gnome-<timestamp>` and `ota-latest`.
- **[`.github/workflows/ota-overlay-sync.yml`](./.github/workflows/ota-overlay-sync.yml)** — Rebuilds `pipa-ota-overlay.tar.gz` and updates `ota-manifest.json` on `ota-latest` when `rootfs.skeleton/**` changes.
- **[`.github/workflows/ota-debs-sync.yml`](./.github/workflows/ota-debs-sync.yml)** — Polls `Imtiaz-Official/pipa-fedora-packages` every 2 hours and republishes updated `.deb` packages, overlay, and manifest to `ota-latest`.

---

### Troubleshooting

- **Washed / high-brightness display after rebooting from Linux -> HyperOS:** Press the Power button once to lock (screen off) and wake the display — Android resets `ktz8866` / DSI panel registers immediately.
- **Camera busy when switching lenses (`-16`):** Run `systemctl --user restart wireplumber` to release `/dev/media0`.
- **DRM playback (Firefox / Chromium):** Widevine CDM is not bundled or altered.

---

### Maintainer & Credits

| Project / Author | Role |
| :--- | :--- |
| **[Imtiaz-Official](https://github.com/Imtiaz-Official)** | `pipa-ubuntu` port, Dual-Boot Suite (`PipaDualBootSwitcher.apk` & Studio), SM8250 U-Boot integration, camera/sensor/GNOME fixes |
| **[rr1111](https://github.com/rr1111/pipa-fedora-builder-43)** | Base `pipa` builder, `linux-pipa` / `kernel-pipa`, `pipa-sound-conf`, and [Pipa Linux Wiki](https://rr1111.github.io/pipa-linux-wiki) |
| **[timoxa0](https://github.com/timoxa0/pipa-fedora-builder)** & **[nik012003](https://github.com/nik012003/nabu-fedora-builder)** | Original `pipa` / `nabu` Linux image builder scripts |
| **[capntrips](https://github.com/capntrips/BootControl)** | Upstream `BootControl` HAL base for the Android switcher app |
| **[Das U-Boot](https://source.denx.de/u-boot/u-boot)** & **[pipa-mainline](https://github.com/pipa-mainline/linux)** | Upstream U-Boot & mainline `pipa` kernel port (`adomerle`, `V1p0ll`, `Lukapanio`, `domin746826`, et al.) |

<sub>Independent community project — not affiliated with Canonical Ltd., Ubuntu, Qualcomm, or Xiaomi.</sub>
