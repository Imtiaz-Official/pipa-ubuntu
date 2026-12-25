# Pipa DualBoot Switcher (`io.pipa.dualboot`)

Android companion app for **Xiaomi Pad 6 (`pipa`)** Android + Fedora Linux 45 dual-boot setups.

Forked from [`capntrips/BootControl`](https://github.com/capntrips/BootControl) and expanded by **[Imtiaz-Official](https://github.com/Imtiaz-Official)**.

## Features
- **One-Tap Slot Switching + Quick Settings Tile:** Switches between Slot A (Android) and Slot B (Fedora) via HAL `IBootControl` with safety checks (`/dev/block/by-name/linux` + Slot B bootability).
- **Android Boot & DTBO Backup:** Backs up `boot_a.img` and `dtbo_a.img` to `/sdcard/Download/PipaDualBoot/`.
- **Partition Size Calculator:** Reads `/sys/class/block/sda/size` and `userdata` (`sda34`) partition geometry, lets you choose your Android/Fedora split (+ optional `esp`), and generates `repartition_twrp.sh`.
- **First-Boot Credential & Wi-Fi Provisioner:** Mounts the `linux` ext4 partition RW from rooted Android and writes `/etc/pipa-firstboot.env` (username, password, root password, hostname, autologin, timezone, Wi-Fi SSID/password) consumed once at boot by `pipa-firstboot.service`.
- **In-App Slot B Flasher:** Flashes `boot.img` to `boot_b`, `root.img` to `linux`, and erases `dtbo_b`.
