#!/usr/bin/env python3
"""
Pipa Dual-Boot Installer (Xiaomi Pad 6 — Android + Ubuntu 26.04)
Zero-TWRP, Pure Python 3 Standard Library (Modern Dark-Mode GUI + Full CLI).

Features:
  - Modern dark-mode Tkinter wizard with sidebar stepper, visual storage split bar,
    and collapsible live console log (plus --cli fallback for headless terminals).
  - Supports BOTH:
      (1) Using already-downloaded local release files / folder / .zip
      (2) Auto-downloading the latest release from Imtiaz-Official/pipa-ubuntu
  - Auto-locates or downloads official Google Android Platform Tools (adb & fastboot).
  - Strict device guard: aborts unless fastboot product == "pipa".
  - Zero-TWRP RAM-only installer image (pipa-installer-boot.img) over USB serial:
      * Mandatory SHA-256 verified PC backups (gpt_sda.bin, boot_<android>.img, dtbo_<android>.img)
      * Byte/sector-exact 1 MiB-aligned sgdisk repartitioning (auto-skipped if linux exists)
      * First-boot account, hostname, timezone, auto-login, and Wi-Fi provisioning
  - Safe testing modes: --probe-only, --backup-only, --dry-run, --restore-android.
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import dataclasses
import datetime
import glob
import hashlib
import json
import os
import platform
import queue
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

APP_TITLE = "Pipa Dual-Boot (Ubuntu)"
APP_SUBTITLE = "Xiaomi Pad 6 (pipa) · Android + Ubuntu 26.04"
APP_VERSION = "1.0.0"
GITHUB_REPO = "Imtiaz-Official/pipa-ubuntu"
GITHUB_API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"

PLATFORM_TOOLS_URLS = {
    "Windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "Linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
    "Darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
}

MIN_ANDROID_GIB = 24
MIN_FEDORA_GIB = 24
ESP_MIB = 128
TAIL_MARGIN_MIB = 4
ALIGN_BYTES = 1048576  # 1 MiB

COMMON_TIMEZONES = [
    "UTC",
    "Asia/Dhaka",
    "Asia/Kolkata",
    "Asia/Karachi",
    "Asia/Shanghai",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Asia/Singapore",
    "Asia/Bangkok",
    "Asia/Jakarta",
    "Asia/Dubai",
    "Asia/Riyadh",
    "Europe/London",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/Istanbul",
    "Europe/Moscow",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Toronto",
    "America/Sao_Paulo",
    "Australia/Sydney",
    "Pacific/Auckland",
]

WINDOWS_TZ_TO_IANA = {
    "Dateline Standard Time": "Etc/GMT+12",
    "UTC-11": "Etc/GMT+11",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Central Standard Time": "America/Chicago",
    "Central America Standard Time": "America/Guatemala",
    "Eastern Standard Time": "America/New_York",
    "SA Pacific Standard Time": "America/Bogota",
    "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Buenos_Aires",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Romance Standard Time": "Europe/Paris",
    "Central European Standard Time": "Europe/Warsaw",
    "GTB Standard Time": "Europe/Bucharest",
    "E. Europe Standard Time": "Europe/Chisinau",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Egypt Standard Time": "Africa/Cairo",
    "FLE Standard Time": "Europe/Kiev",
    "Turkey Standard Time": "Europe/Istanbul",
    "Israel Standard Time": "Asia/Jerusalem",
    "Arabic Standard Time": "Asia/Baghdad",
    "Arab Standard Time": "Asia/Riyadh",
    "Russian Standard Time": "Europe/Moscow",
    "Iran Standard Time": "Asia/Tehran",
    "Arabian Standard Time": "Asia/Dubai",
    "Caucasus Standard Time": "Asia/Yerevan",
    "Afghanistan Standard Time": "Asia/Kabul",
    "Pakistan Standard Time": "Asia/Karachi",
    "West Asia Standard Time": "Asia/Tashkent",
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Central Asia Standard Time": "Asia/Almaty",
    "Myanmar Standard Time": "Asia/Yangon",
    "SE Asia Standard Time": "Asia/Bangkok",
    "China Standard Time": "Asia/Shanghai",
    "Singapore Standard Time": "Asia/Singapore",
    "Taipei Standard Time": "Asia/Taipei",
    "W. Australia Standard Time": "Australia/Perth",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "Cen. Australia Standard Time": "Australia/Adelaide",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "New Zealand Standard Time": "Pacific/Auckland",
}


def detect_pc_iana_timezone() -> str:
    """Detect the current PC's IANA timezone (e.g. 'Asia/Dhaka') using stdlib only."""
    try:
        sysname = platform.system()
        if sysname == "Windows":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation",
            ) as k:
                tz_key, _ = winreg.QueryValueEx(k, "TimeZoneKeyName")
                tz_key = str(tz_key).strip()
                if tz_key in WINDOWS_TZ_TO_IANA:
                    return WINDOWS_TZ_TO_IANA[tz_key]
        else:
            env_tz = os.environ.get("TZ", "").strip()
            if "/" in env_tz and not env_tz.startswith(":"):
                return env_tz
            lt = Path("/etc/localtime")
            if lt.is_symlink():
                target = str(lt.resolve())
                if "/zoneinfo/" in target:
                    return target.split("/zoneinfo/", 1)[1]
            tzf = Path("/etc/timezone")
            if tzf.is_file():
                cand = tzf.read_text(encoding="utf-8", errors="ignore").strip()
                if cand:
                    return cand
    except Exception:
        pass
    return "UTC"


# ============================================================================
# Data Models & Pure Logic (Fully Unit-Testable)
# ============================================================================

@dataclasses.dataclass
class PartitionEntry:
    number: int
    name: str
    start_512: int
    size_512: int
    dev: str

    @property
    def start_bytes(self) -> int:
        return self.start_512 * 512

    @property
    def size_bytes(self) -> int:
        return self.size_512 * 512

    @property
    def size_gib(self) -> float:
        return self.size_bytes / (1024 ** 3)


@dataclasses.dataclass
class ProbeInfo:
    version: int
    disk: str
    disk_bytes: int
    sector_bytes: int
    total_sectors: int
    sgdisk_verify: str
    boot_a_dev: str
    dtbo_a_dev: str
    boot_b_dev: str
    dtbo_b_dev: str
    userdata_dev: str
    linux_dev: str
    esp_dev: str
    partitions: List[PartitionEntry]
    dtbo_a_state: str = "unknown"
    dtbo_b_state: str = "unknown"

    @property
    def disk_gib(self) -> float:
        return self.disk_bytes / (1024 ** 3)

    @property
    def has_linux(self) -> bool:
        return bool(self.linux_dev) or any(p.name == "linux" for p in self.partitions)

    @property
    def userdata_part(self) -> Optional[PartitionEntry]:
        for p in self.partitions:
            if p.name == "userdata":
                return p
        return None


@dataclasses.dataclass
class RepartitionPlan:
    sector_bytes: int
    disk_bytes: int
    userdata_num: int
    userdata_start_lba: int
    userdata_end_lba: int
    esp_num: Optional[int]
    esp_start_lba: Optional[int]
    esp_end_lba: Optional[int]
    linux_num: int
    linux_start_lba: int
    linux_end_lba: int
    android_gib: float
    esp_mib: int
    fedora_gib: float
    include_esp: bool
    requested_fedora_gib: int


@dataclasses.dataclass
class FirstBootConfig:
    username: str = "user"
    password: str = "147147"
    root_password: str = "ubuntu"
    hostname: str = "pipa-ubuntu"
    timezone: str = "UTC"
    autologin: bool = False
    wifi_ssid: str = ""
    wifi_pass: str = ""


@dataclasses.dataclass
class LocalReleaseAssets:
    base_dir: Optional[Path] = None
    fedora_archive: Optional[Path] = None
    boot_img: Optional[Path] = None
    root_img: Optional[Path] = None
    installer_boot_img: Optional[Path] = None
    dualboot_apk: Optional[Path] = None


@dataclasses.dataclass
class DeviceSnapshot:
    mode: str = "none"  # none | adb | adb_unauth | adb_offline | fastboot | installer | wrong_device | driver_issue
    adb_serial: str = ""
    adb_state: str = "none"  # none | device | unauthorized | offline | recovery
    adb_product: str = ""
    adb_model: str = ""
    fastboot_serial: str = ""
    fastboot_product: str = ""
    fastboot_slot: str = ""
    serial_port: str = ""
    driver_warning: str = ""
    headline: str = "No tablet detected"
    detail: str = "Connect Xiaomi Pad 6 via USB data cable"
    hint: str = "Enable USB Debugging in Android, or hold Volume Down + Power for Fastboot."


def parse_probe_lines(lines: List[str]) -> ProbeInfo:
    kv: Dict[str, str] = {}
    parts: List[PartitionEntry] = []
    for raw in lines:
        line = raw.strip()
        if not line or line in ("BEGIN", "END"):
            continue
        if line.startswith("PART="):
            body = line[5:]
            fields = body.split(":")
            if len(fields) >= 5:
                parts.append(
                    PartitionEntry(
                        number=int(fields[0]),
                        name=fields[1],
                        start_512=int(fields[2]),
                        size_512=int(fields[3]),
                        dev=fields[4],
                    )
                )
        elif "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    parts.sort(key=lambda p: p.number)
    return ProbeInfo(
        version=int(kv.get("VERSION", "1")),
        disk=kv.get("DISK", "/dev/sda"),
        disk_bytes=int(kv.get("DISK_BYTES", "0")),
        sector_bytes=int(kv.get("SECTOR_BYTES", "4096")),
        total_sectors=int(kv.get("TOTAL_SECTORS", "0")),
        sgdisk_verify=kv.get("SGDISK_VERIFY", "UNKNOWN"),
        boot_a_dev=kv.get("BOOT_A_DEV", ""),
        dtbo_a_dev=kv.get("DTBO_A_DEV", ""),
        boot_b_dev=kv.get("BOOT_B_DEV", ""),
        dtbo_b_dev=kv.get("DTBO_B_DEV", ""),
        userdata_dev=kv.get("USERDATA_DEV", ""),
        linux_dev=kv.get("LINUX_DEV", ""),
        esp_dev=kv.get("ESP_DEV", ""),
        partitions=parts,
        dtbo_a_state=kv.get("DTBO_A_STATE", "unknown").strip().lower() or "unknown",
        dtbo_b_state=kv.get("DTBO_B_STATE", "unknown").strip().lower() or "unknown",
    )


def opposite_slot(slot: str) -> str:
    """Return the opposite A/B slot ('a' <-> 'b')."""
    s = (slot or "").strip().lower().lstrip("_")
    if s == "a":
        return "b"
    if s == "b":
        return "a"
    raise ValueError(f"Invalid A/B slot {slot!r}; expected 'a' or 'b'.")


def detect_slots(
    tools: Optional["ToolRunner"],
    probe: Optional[ProbeInfo] = None,
    override_android_slot: Optional[str] = None,
) -> Tuple[str, str, str]:
    """
    Determine (android_slot, linux_slot, source) dynamically.
    Priority:
      1. Manual override ('a' or 'b')
      2. ADB `getprop ro.boot.slot_suffix`
      3. Probe `dtbo_a_state` / `dtbo_b_state` (stock vs empty)
      4. Fastboot `current-slot` (only when !probe.has_linux)
      5. Default fallback ('a', 'b', 'default')
    """
    ov = (override_android_slot or "").strip().lower().lstrip("_")
    if ov and ov != "auto":
        if ov not in ("a", "b"):
            raise ValueError(f"Invalid override_android_slot {override_android_slot!r}; expected 'a', 'b', or 'auto'.")
        return ov, opposite_slot(ov), "manual"

    if tools is not None and getattr(tools, "adb", None):
        try:
            if tools.adb_devices():
                res = tools._run([tools.adb, "shell", "getprop", "ro.boot.slot_suffix"], timeout=8)
                if getattr(res, "returncode", 0) == 0:
                    suffix = (res.stdout or "").strip().lower().lstrip("_")
                    if suffix in ("a", "b"):
                        return suffix, opposite_slot(suffix), "adb"
        except Exception:
            pass

    if probe is not None:
        a_st = (probe.dtbo_a_state or "").strip().lower()
        b_st = (probe.dtbo_b_state or "").strip().lower()
        if a_st == "stock" and b_st == "empty":
            return "a", "b", "probe"
        if b_st == "stock" and a_st == "empty":
            return "b", "a", "probe"

    has_linux = bool(probe and probe.has_linux)
    if not has_linux and tools is not None and getattr(tools, "fastboot", None):
        try:
            if tools.fastboot_devices():
                fb_slot = (tools.fastboot_getvar("current-slot") or "").strip().lower().lstrip("_")
                if fb_slot in ("a", "b"):
                    return fb_slot, opposite_slot(fb_slot), "fastboot"
        except Exception:
            pass

    return "a", "b", "default"


def compute_repartition_plan(
    probe: ProbeInfo,
    fedora_gib: int,
    include_esp: bool = True,
) -> RepartitionPlan:
    """
    Mirrors the exact LBA arithmetic used by pipa-installer-agent.sh on the tablet:
      - Preserves userdata's exact start LBA (never truncates downward into rescue)
      - Aligns all new partition boundaries to 1 MiB (256 sectors on 4096B UFS)
      - Leaves 4 MiB tail safety margin for backup GPT
      - Requires userdata to be the last partition on /dev/sda
      - Requires >= 24 GiB for both Android userdata and Fedora linux
    """
    if fedora_gib < MIN_FEDORA_GIB:
        raise ValueError(f"Fedora size must be at least {MIN_FEDORA_GIB} GiB (got {fedora_gib}).")

    if probe.has_linux:
        raise ValueError("A 'linux' partition already exists on /dev/sda; skip repartitioning.")

    ud = probe.userdata_part
    if ud is None:
        raise ValueError("Could not find 'userdata' partition on /dev/sda.")

    max_num = max(p.number for p in probe.partitions)
    max_start = max(p.start_512 for p in probe.partitions)
    if ud.number != max_num or ud.start_512 != max_start:
        raise ValueError(
            f"'userdata' (#{ud.number}) is not the last partition on /dev/sda; aborting for safety."
        )

    sector_bytes = probe.sector_bytes
    if sector_bytes <= 0 or sector_bytes % 512 != 0:
        raise ValueError(f"Unsupported logical sector size: {sector_bytes}")

    mult = sector_bytes // 512
    if ud.start_512 % mult != 0:
        raise ValueError(
            f"userdata start sector ({ud.start_512} * 512B) is not aligned to {sector_bytes}B sectors."
        )

    ud_start_lba = ud.start_512 // mult
    total_lba = probe.disk_bytes // sector_bytes
    align_lba = ALIGN_BYTES // sector_bytes
    tail_lba = TAIL_MARGIN_MIB * align_lba
    last_usable_lba = ((total_lba - tail_lba) // align_lba) * align_lba - 1

    fedora_lba = fedora_gib * 1024 * align_lba
    esp_lba = (ESP_MIB * align_lba) if include_esp else 0
    min_android_lba = MIN_ANDROID_GIB * 1024 * align_lba

    linux_start_lba = ((last_usable_lba + 1 - fedora_lba) // align_lba) * align_lba
    if include_esp:
        esp_start_lba = linux_start_lba - esp_lba
        esp_end_lba = linux_start_lba - 1
        ud_end_lba = esp_start_lba - 1
        esp_num = ud.number + 1
        linux_num = ud.number + 2
    else:
        esp_start_lba = None
        esp_end_lba = None
        ud_end_lba = linux_start_lba - 1
        esp_num = None
        linux_num = ud.number + 1

    ud_sectors = ud_end_lba - ud_start_lba + 1
    if ud_sectors < min_android_lba:
        max_fed = max_fedora_gib_for_probe(probe, include_esp)
        raise ValueError(
            f"Requested {fedora_gib} GiB for Fedora leaves less than {MIN_ANDROID_GIB} GiB for Android "
            f"(maximum safe Fedora size: {max_fed} GiB)."
        )

    # Verify zero overlap with partition immediately preceding userdata (e.g. sda33 rescue)
    for p in probe.partitions:
        if p.number < ud.number:
            prev_end_bytes = (p.start_512 + p.size_512) * 512
            if ud_start_lba * sector_bytes < prev_end_bytes:
                raise ValueError(f"Overlap detected with partition #{p.number} ({p.name})!")

    android_gib = (ud_sectors * sector_bytes) / (1024 ** 3)
    actual_fedora_gib = ((last_usable_lba - linux_start_lba + 1) * sector_bytes) / (1024 ** 3)

    return RepartitionPlan(
        sector_bytes=sector_bytes,
        disk_bytes=probe.disk_bytes,
        userdata_num=ud.number,
        userdata_start_lba=ud_start_lba,
        userdata_end_lba=ud_end_lba,
        esp_num=esp_num,
        esp_start_lba=esp_start_lba,
        esp_end_lba=esp_end_lba,
        linux_num=linux_num,
        linux_start_lba=linux_start_lba,
        linux_end_lba=last_usable_lba,
        android_gib=android_gib,
        esp_mib=ESP_MIB if include_esp else 0,
        fedora_gib=actual_fedora_gib,
        include_esp=include_esp,
        requested_fedora_gib=fedora_gib,
    )


def max_fedora_gib_for_probe(probe: ProbeInfo, include_esp: bool = True) -> int:
    ud = probe.userdata_part
    if ud is None or probe.sector_bytes <= 0:
        return MIN_FEDORA_GIB
    mult = probe.sector_bytes // 512
    ud_start_lba = ud.start_512 // mult
    total_lba = probe.disk_bytes // probe.sector_bytes
    align_lba = ALIGN_BYTES // probe.sector_bytes
    tail_lba = TAIL_MARGIN_MIB * align_lba
    last_usable_lba = ((total_lba - tail_lba) // align_lba) * align_lba - 1
    usable_lba = last_usable_lba - ud_start_lba + 1
    esp_lba = (ESP_MIB * align_lba) if include_esp else 0
    min_android_lba = MIN_ANDROID_GIB * 1024 * align_lba
    avail_fedora_lba = usable_lba - esp_lba - min_android_lba
    return max(MIN_FEDORA_GIB, avail_fedora_lba // (1024 * align_lba))


def shell_single_quote(val: str) -> str:
    """POSIX-safe single-quoting for bash 'source /etc/pipa-firstboot.env'."""
    return "'" + val.replace("'", "'\"'\"'") + "'"


def build_firstboot_env(cfg: FirstBootConfig) -> str:
    """Validate and render /etc/pipa-firstboot.env consumed by pipa-firstboot.service."""
    if not re.match(r"^[a-z_][a-z0-9_-]{0,31}$", cfg.username):
        raise ValueError(
            "Invalid Linux username: use lowercase letters, digits, '_' or '-', starting with a letter."
        )
    if not cfg.password:
        raise ValueError("User password cannot be empty.")
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$", cfg.hostname):
        raise ValueError("Invalid hostname: use letters, digits, '-' or '.'.")

    lines = [
        "# Generated by Pipa Dual-Boot PC Installer",
        f"PIPA_USERNAME={shell_single_quote(cfg.username)}",
        f"PIPA_PASSWORD={shell_single_quote(cfg.password)}",
        f"PIPA_ROOT_PASSWORD={shell_single_quote(cfg.root_password or 'ubuntu')}",
        f"PIPA_HOSTNAME={shell_single_quote(cfg.hostname)}",
        f"PIPA_TIMEZONE={shell_single_quote(cfg.timezone or 'UTC')}",
        f"PIPA_AUTOLOGIN={'1' if cfg.autologin else '0'}",
    ]
    if cfg.wifi_ssid.strip():
        lines.append(f"PIPA_WIFI_SSID={shell_single_quote(cfg.wifi_ssid.strip())}")
        if cfg.wifi_pass:
            lines.append(f"PIPA_WIFI_PASS={shell_single_quote(cfg.wifi_pass)}")
    return "\n".join(lines) + "\n"


def is_pipa_identifier(val: str) -> bool:
    v = (val or "").strip().lower()
    return v == "pipa" or v.startswith("pipa_")


def assert_product_is_pipa(product_str: str) -> None:
    if not is_pipa_identifier(product_str):
        raise RuntimeError(
            f"SAFETY ABORT: Connected device reports product='{product_str}', expected 'pipa' "
            "(Xiaomi Pad 6). Refusing to touch a different device!"
        )


def discover_local_assets(
    selected_path: Optional[Path],
    script_dir: Optional[Path] = None,
) -> LocalReleaseAssets:
    """
    Scan a user-selected file or folder (and optionally the script directory as fallback
    for pipa-installer-boot.img) to locate Fedora archive / unpacked images / installer boot / APK.
    """
    assets = LocalReleaseAssets()
    search_dirs: List[Path] = []

    if selected_path is not None:
        p = Path(selected_path)
        if p.is_file():
            name_low = p.name.lower()
            if name_low.endswith(".zip") or name_low.endswith(".tar.zst"):
                if "installer" not in name_low:
                    assets.fedora_archive = p
            elif name_low == "pipa-installer-boot.img":
                assets.installer_boot_img = p
            elif name_low.endswith(".apk"):
                assets.dualboot_apk = p
            elif name_low == "root.img":
                assets.root_img = p
            elif name_low in ("boot.img", "boot-gnome.img"):
                assets.boot_img = p
            assets.base_dir = p.parent
            search_dirs.append(p.parent)
        elif p.is_dir():
            assets.base_dir = p
            search_dirs.append(p)

    if script_dir is not None and Path(script_dir) not in search_dirs:
        search_dirs.append(Path(script_dir))

    for idx, d in enumerate(search_dirs):
        if not d.is_dir():
            continue
        is_primary = idx == 0 and selected_path is not None

        if assets.fedora_archive is None and (is_primary or selected_path is None):
            cands = [
                f for f in (
                    list(d.glob("pipa-ubuntu-*.zip"))
                    + list(d.glob("pipa-ubuntu-*.tar.zst"))
                    + list(d.glob("pipa-fedora-*.zip"))
                    + list(d.glob("pipa-fedora-*.tar.zst"))
                )
                if "installer" not in f.name.lower()
            ]
            cands.sort(key=lambda x: x.stat().st_mtime, reverse=True)
            if cands:
                assets.fedora_archive = cands[0]

        if assets.boot_img is None and (is_primary or selected_path is None):
            for bn in ("boot.img", "boot-gnome.img"):
                cand = d / bn
                if cand.is_file():
                    assets.boot_img = cand
                    break

        if assets.root_img is None and (is_primary or selected_path is None):
            cand = d / "root.img"
            if cand.is_file():
                assets.root_img = cand

        if assets.installer_boot_img is None:
            cand = d / "pipa-installer-boot.img"
            if cand.is_file():
                assets.installer_boot_img = cand

        if assets.dualboot_apk is None:
            for apk_name in ("PipaDualBootSwitcher.apk", "app-debug.apk"):
                cand = d / apk_name
                if cand.is_file():
                    assets.dualboot_apk = cand
                    break

    return assets


def unpack_chunk_header(hdr: bytes) -> Tuple[int, int]:
    """Decode a 10-byte pipa_io chunk header: b'CK' + u32_be(len) + u32_be(crc)."""
    if len(hdr) != 10 or hdr[:2] != b"CK":
        raise ValueError(f"Invalid chunk header: {hdr!r}")
    length, crc = struct.unpack(">II", hdr[2:])
    return length, crc


# ============================================================================
# Cross-Platform USB Serial Transport (Win32 ctypes / POSIX termios)
# ============================================================================

class SerialTransport:
    def __init__(self, port: str):
        self.port = port
        self._is_win = platform.system() == "Windows"
        self._handle = None
        self._fd: Optional[int] = None

    def open(self) -> None:
        if self._is_win:
            self._open_win32()
        else:
            self._open_posix()

    def close(self) -> None:
        if self._is_win and self._handle is not None:
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None
        elif self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def _open_win32(self) -> None:
        k32 = ctypes.windll.kernel32
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        OPEN_EXISTING = 3
        INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

        k32.CreateFileW.restype = ctypes.c_void_p
        dev = f"\\\\.\\{self.port}" if not self.port.startswith("\\\\.\\") else self.port
        h = k32.CreateFileW(dev, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        if not h or h == INVALID_HANDLE_VALUE:
            err = ctypes.GetLastError()
            raise OSError(f"Failed to open {self.port} (Win32 error {err})")

        class DCB(ctypes.Structure):
            _fields_ = [
                ("DCBlength", ctypes.c_uint32),
                ("BaudRate", ctypes.c_uint32),
                ("fBitFields", ctypes.c_uint32),
                ("wReserved", ctypes.c_uint16),
                ("XonLim", ctypes.c_uint16),
                ("XoffLim", ctypes.c_uint16),
                ("ByteSize", ctypes.c_uint8),
                ("Parity", ctypes.c_uint8),
                ("StopBits", ctypes.c_uint8),
                ("XonChar", ctypes.c_char),
                ("XoffChar", ctypes.c_char),
                ("ErrorChar", ctypes.c_char),
                ("EofChar", ctypes.c_char),
                ("EvtChar", ctypes.c_char),
                ("wReserved1", ctypes.c_uint16),
            ]

        class COMMTIMEOUTS(ctypes.Structure):
            _fields_ = [
                ("ReadIntervalTimeout", ctypes.c_uint32),
                ("ReadTotalTimeoutMultiplier", ctypes.c_uint32),
                ("ReadTotalTimeoutConstant", ctypes.c_uint32),
                ("WriteTotalTimeoutMultiplier", ctypes.c_uint32),
                ("WriteTotalTimeoutConstant", ctypes.c_uint32),
            ]

        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        k32.GetCommState(ctypes.c_void_p(h), ctypes.byref(dcb))
        dcb.BaudRate = 115200
        dcb.ByteSize = 8
        dcb.Parity = 0
        dcb.StopBits = 0
        # fBinary=1, fDtrControl=1 (enable), fRtsControl=1 (enable)
        dcb.fBitFields = 0x0001 | (1 << 4) | (1 << 12)
        k32.SetCommState(ctypes.c_void_p(h), ctypes.byref(dcb))

        to = COMMTIMEOUTS(50, 0, 250, 0, 30000)
        k32.SetCommTimeouts(ctypes.c_void_p(h), ctypes.byref(to))
        k32.SetupComm(ctypes.c_void_p(h), 4 * 1024 * 1024, 4 * 1024 * 1024)
        k32.PurgeComm(ctypes.c_void_p(h), 0x000F)
        self._handle = h

    def _open_posix(self) -> None:
        import termios

        fd = os.open(self.port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 2
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIOFLUSH)
        self._fd = fd

    def write_all(self, data: bytes) -> None:
        if self._is_win:
            k32 = ctypes.windll.kernel32
            mv = memoryview(data)
            off = 0
            while off < len(data):
                chunk = bytes(mv[off:])
                written = ctypes.c_uint32(0)
                ok = k32.WriteFile(
                    ctypes.c_void_p(self._handle),
                    chunk,
                    len(chunk),
                    ctypes.byref(written),
                    None,
                )
                if not ok:
                    raise OSError(f"WriteFile failed on {self.port} (err={ctypes.GetLastError()})")
                off += written.value
        else:
            assert self._fd is not None
            off = 0
            while off < len(data):
                n = os.write(self._fd, data[off:])
                if n <= 0:
                    raise OSError(f"write failed on {self.port}")
                off += n

    def read_some(self, max_bytes: int, timeout: float = 1.0) -> bytes:
        deadline = time.monotonic() + timeout
        if self._is_win:
            k32 = ctypes.windll.kernel32
            buf = ctypes.create_string_buffer(max_bytes)
            while time.monotonic() < deadline:
                errs = ctypes.c_uint32(0)
                k32.ClearCommError(ctypes.c_void_p(self._handle), ctypes.byref(errs), None)
                got = ctypes.c_uint32(0)
                ok = k32.ReadFile(
                    ctypes.c_void_p(self._handle),
                    buf,
                    max_bytes,
                    ctypes.byref(got),
                    None,
                )
                if not ok:
                    raise OSError(f"ReadFile failed on {self.port} (err={ctypes.GetLastError()})")
                if got.value > 0:
                    return buf.raw[: got.value]
            return b""
        else:
            import select

            assert self._fd is not None
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return b""
                r, _, _ = select.select([self._fd], [], [], min(0.25, rem))
                if r:
                    data = os.read(self._fd, max_bytes)
                    if data:
                        return data

    def read_exact(self, n: int, timeout: float = 15.0) -> bytes:
        deadline = time.monotonic() + timeout
        out = bytearray()
        while len(out) < n:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"Timed out reading {n} bytes from {self.port} (got {len(out)})")
            chunk = self.read_some(n - len(out), timeout=min(1.0, rem))
            if chunk:
                out.extend(chunk)
        return bytes(out)

    def read_line(self, timeout: float = 15.0) -> str:
        deadline = time.monotonic() + timeout
        buf = bytearray()
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"Timed out waiting for line from {self.port}")
            ch = self.read_some(1, timeout=min(0.5, rem))
            if not ch:
                continue
            if ch == b"\r":
                continue
            if ch == b"\n":
                return buf.decode("utf-8", errors="replace")
            buf.extend(ch)

    def drain(self) -> None:
        while self.read_some(4096, timeout=0.05):
            pass


def _winreg_usb_gadget_com_ports() -> Tuple[List[str], List[str]]:
    """
    Fast sub-millisecond Windows Registry lookup for serial ports.
    Returns (verified_gadget_ports, generic_usb_ports).
    Strictly excludes Bluetooth modems (BthModem) and virtual/motherboard COM ports
    from verified USB gadget ports so unconnected laptops never show false positives.
    """
    gadget_ports: List[str] = []
    generic_usb_ports: List[str] = []
    try:
        import winreg

        # 1. Check USB\VID_0525 (Linux USB Serial Gadget used by pipa-installer-boot.img)
        enum_root = r"SYSTEM\CurrentControlSet\Enum\USB"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, enum_root) as usb_key:
            idx = 0
            while True:
                try:
                    dev_id = winreg.EnumKey(usb_key, idx)
                    idx += 1
                except OSError:
                    break
                up = dev_id.upper()
                if "VID_0525" not in up:
                    continue
                with winreg.OpenKey(usb_key, dev_id) as vid_key:
                    j = 0
                    while True:
                        try:
                            inst_id = winreg.EnumKey(vid_key, j)
                            j += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(vid_key, f"{inst_id}\\Device Parameters") as dp:
                                port_name, _ = winreg.QueryValueEx(dp, "PortName")
                                if isinstance(port_name, str) and port_name.upper().startswith("COM"):
                                    # Confirm this COM port is currently active in SERIALCOMM!
                                    if port_name not in gadget_ports:
                                        gadget_ports.append(port_name)
                        except OSError:
                            pass

        # 2. Cross-check active ports in HARDWARE\DEVICEMAP\SERIALCOMM
        active_usbser: List[str] = []
        active_all: set[str] = set()
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM") as sc:
                k = 0
                while True:
                    try:
                        dev_name, port_val, _ = winreg.EnumValue(sc, k)
                        k += 1
                    except OSError:
                        break
                    if not isinstance(port_val, str):
                        continue
                    active_all.add(port_val)
                    dlow = str(dev_name).lower()
                    # Ignore Bluetooth modems (\Device\BthModem*) completely!
                    if "bthmodem" in dlow:
                        continue
                    if "usbser" in dlow:
                        active_usbser.append(port_val)
        except OSError:
            pass

        gadget_ports = [p for p in gadget_ports if p in active_all]
        generic_usb_ports = [p for p in active_usbser if p not in gadget_ports]
    except Exception:
        pass
    return gadget_ports, generic_usb_ports


def _winreg_fastboot_driver_warning() -> str:
    """Detect connected Android/Xiaomi Fastboot USB device missing a Windows driver."""
    if platform.system() != "Windows":
        return ""
    try:
        import winreg

        enum_usb = r"SYSTEM\CurrentControlSet\Enum\USB"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, enum_usb) as usb_key:
            idx = 0
            while True:
                try:
                    dev_id = winreg.EnumKey(usb_key, idx)
                    idx += 1
                except OSError:
                    break
                up = dev_id.upper()
                if "VID_18D1&PID_D00D" not in up and "VID_2717" not in up:
                    continue
                with winreg.OpenKey(usb_key, dev_id) as vid_key:
                    j = 0
                    while True:
                        try:
                            inst_id = winreg.EnumKey(vid_key, j)
                            j += 1
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(vid_key, inst_id) as ik:
                                cfg, _ = winreg.QueryValueEx(ik, "ConfigFlags")
                                service = ""
                                try:
                                    service, _ = winreg.QueryValueEx(ik, "Service")
                                except OSError:
                                    pass
                                if cfg & 0x40 or (not service and "PID_D00D" in up):
                                    return "Fastboot USB driver missing (check Windows Update -> Optional Updates)"
                        except OSError:
                            pass
    except Exception:
        pass
    return ""


def discover_serial_ports(include_generic_usb: bool = False) -> List[str]:
    """
    Return active USB serial ports for Pipa Installer (VID_0525).
    Filters out Bluetooth SPP COM ports (BthModem) to prevent false positives.
    """
    sysname = platform.system()
    if sysname == "Windows":
        gadget, generic = _winreg_usb_gadget_com_ports()
        return (gadget + generic) if include_generic_usb else gadget
    elif sysname == "Darwin":
        return sorted(glob.glob("/dev/cu.usbmodem*"))
    else:
        verified: List[str] = []
        generic: List[str] = []
        for dev in sorted(glob.glob("/dev/ttyACM*")):
            tty_name = Path(dev).name
            vid_file = Path(f"/sys/class/tty/{tty_name}/device/../idVendor")
            try:
                if vid_file.is_file() and vid_file.read_text().strip().lower() == "0525":
                    verified.append(dev)
                    continue
            except Exception:
                pass
            generic.append(dev)
        return (verified + generic) if include_generic_usb else (verified or generic)


class PipaAgentClient:
    """High-level client for pipa-installer-boot.img over USB serial."""

    def __init__(self, port: str, log: Callable[[str, str], None]):
        self.port = port
        self.log = log
        self.ser = SerialTransport(port)
        self.caps: set[str] = set()

    def __enter__(self) -> "PipaAgentClient":
        self.ser.open()
        return self

    def __exit__(self, *exc) -> None:
        self.ser.close()

    def ping(self, retries: int = 5) -> str:
        for _ in range(retries):
            self.ser.drain()
            self.ser.write_all(b"PING\n")
            try:
                line = self.ser.read_line(timeout=2.5)
                if line.startswith("OK PONG"):
                    self.caps = set()
                    if "CAPS=" in line:
                        for tok in line.split("CAPS=", 1)[1].split():
                            self.caps.add(tok.strip())
                    return line
            except TimeoutError:
                time.sleep(0.3)
        raise TimeoutError(f"No PIPA-INSTALLER response on {self.port}")

    def probe(self) -> ProbeInfo:
        self.ser.drain()
        self.ser.write_all(b"PROBE\n")
        lines: List[str] = []
        started = False
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            line = self.ser.read_line(timeout=5.0)
            if line == "BEGIN":
                started = True
                continue
            if line == "END":
                break
            if started:
                lines.append(line)
        if not started:
            raise RuntimeError("PROBE did not receive BEGIN/END block from installer agent.")
        return parse_probe_lines(lines)

    def backup(
        self,
        target: str,
        dest_file: Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, str]:
        self.ser.drain()
        self.ser.write_all(f"BACKUP {target}\n".encode("ascii"))
        hdr_line = self.ser.read_line(timeout=30.0)
        if hdr_line.startswith("ERR"):
            raise RuntimeError(f"Tablet refused BACKUP {target}: {hdr_line}")
        parts = hdr_line.split()
        if len(parts) < 5 or parts[0] != "STREAM_BEGIN":
            raise RuntimeError(f"Unexpected BACKUP header: {hdr_line!r}")

        expected_bytes = int(parts[2])
        expected_sha = parts[3].lower()
        codec = parts[4]
        if codec != "gzip":
            raise RuntimeError(f"Unsupported backup stream codec: {codec}")

        dest_file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = dest_file.with_suffix(dest_file.suffix + ".part")
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        sha = hashlib.sha256()
        raw_written = 0
        comp_received = 0

        with open(tmp_file, "wb") as f:
            self.ser.write_all(b"N")
            while True:
                retries = 0
                while True:
                    try:
                        hdr = self.ser.read_exact(10, timeout=20.0)
                        length, expected_crc = unpack_chunk_header(hdr)
                        payload = self.ser.read_exact(length, timeout=20.0) if length > 0 else b""
                        actual_crc = (zlib.crc32(payload) & 0xFFFFFFFF) if length > 0 else 0
                        if actual_crc != expected_crc:
                            raise ValueError(
                                f"CRC mismatch (expected {expected_crc:#x}, got {actual_crc:#x})"
                            )
                        break
                    except (ValueError, TimeoutError) as e:
                        retries += 1
                        if retries > 5:
                            self.ser.write_all(b"A")
                            raise RuntimeError(f"Backup transfer failed for {target}: {e}")
                        self.log("WARN", f"Retrying chunk for {target} ({e})...")
                        self.ser.drain()
                        self.ser.write_all(b"R")

                if length == 0:
                    break

                comp_received += length
                raw_chunk = decomp.decompress(payload)
                if raw_chunk:
                    f.write(raw_chunk)
                    sha.update(raw_chunk)
                    raw_written += len(raw_chunk)
                    if progress_cb:
                        progress_cb(raw_written, expected_bytes)

                self.ser.write_all(b"N")

            tail = decomp.flush()
            if tail:
                f.write(tail)
                sha.update(tail)
                raw_written += len(tail)
                if progress_cb:
                    progress_cb(raw_written, expected_bytes)

        actual_sha = sha.hexdigest().lower()
        if raw_written != expected_bytes or actual_sha != expected_sha:
            tmp_file.unlink(missing_ok=True)
            raise RuntimeError(
                f"SHA-256 verification failed for {target}! "
                f"bytes={raw_written}/{expected_bytes}, sha={actual_sha[:12]}!={expected_sha[:12]}"
            )

        tmp_file.replace(dest_file)
        return raw_written, actual_sha

    def repartition(self, fedora_gib: int, include_esp: bool, confirm_token: str) -> str:
        if confirm_token != "PIPA_WIPE_USERDATA":
            raise ValueError("Refusing to send REPART without PIPA_WIPE_USERDATA token.")
        esp_flag = 1 if include_esp else 0
        self.ser.drain()
        self.ser.write_all(f"REPART {fedora_gib} {esp_flag} {confirm_token}\n".encode("ascii"))
        reply = self.ser.read_line(timeout=60.0)
        if not reply.startswith("OK "):
            raise RuntimeError(f"Repartition failed on tablet: {reply}")
        return reply

    def provision(self, env_content: str) -> str:
        b64 = base64.b64encode(env_content.encode("utf-8")).decode("ascii")
        self.ser.drain()
        self.ser.write_all(f"PROVISION {b64}\n".encode("ascii"))
        reply = self.ser.read_line(timeout=30.0)
        if not reply.startswith("OK "):
            raise RuntimeError(f"First-boot provisioning failed: {reply}")
        return reply

    def flash_linux(
        self,
        root_img: Path,
        progress_cb: Optional[Callable[[int, int, float], None]] = None,
    ) -> str:
        total_bytes = root_img.stat().st_size
        self.ser.drain()
        self.ser.write_all(f"FLASH_LINUX {total_bytes}\n".encode("ascii"))
        hdr = self.ser.read_line(timeout=30.0)
        if not hdr.startswith("READY_FLASH"):
            raise RuntimeError(f"Tablet refused FLASH_LINUX: {hdr}")
        ready = self.ser.read_line(timeout=30.0)
        if ready != "READY":
            raise RuntimeError(f"pipa_io recv not ready: {ready}")

        t0 = time.monotonic()
        sent = 0
        chunk_sz = 65536
        zeros = b"\x00" * chunk_sz
        with open(root_img, "rb") as f:
            while True:
                data = f.read(chunk_sz)
                if not data:
                    break
                if len(data) == chunk_sz and data == zeros:
                    frame = b"ZF" + struct.pack(">II", chunk_sz, (~chunk_sz) & 0xFFFFFFFF)
                else:
                    crc = zlib.crc32(data) & 0xFFFFFFFF
                    frame = b"CK" + struct.pack(">II", len(data), crc) + data
                for attempt in range(6):
                    self.ser.write_all(frame)
                    ack = self.ser.read_exact(1, timeout=30.0)
                    if ack == b"N":
                        break
                    if ack == b"R" and attempt < 5:
                        continue
                    raise RuntimeError(f"FLASH_LINUX chunk write aborted at {sent} bytes (ack={ack!r})")
                sent += len(data)
                if progress_cb:
                    el = max(0.05, time.monotonic() - t0)
                    progress_cb(sent, total_bytes, (sent / 1_048_576.0) / el)

        eof_frame = b"CK" + struct.pack(">II", 0, 0)
        self.ser.write_all(eof_frame)
        end_ack = self.ser.read_exact(1, timeout=60.0)
        if end_ack != b"O":
            raise RuntimeError(f"FLASH_LINUX EOF ack failed: {end_ack!r}")
        reply = self.ser.read_line(timeout=180.0)
        if not reply.startswith("OK FLASHED"):
            raise RuntimeError(f"FLASH_LINUX verification/e2fsck failed: {reply}")
        return reply

    def flash_linux_fast(
        self,
        root_img: Path,
        progress_cb: Optional[Callable[[int, int, float], None]] = None,
    ) -> str:
        total_bytes = root_img.stat().st_size
        self.ser.drain()
        self.ser.write_all(f"FLASH_LINUX_FAST {total_bytes}\n".encode("ascii"))
        hdr = self.ser.read_line(timeout=30.0)
        if not hdr.startswith("READY_FLASH_FAST"):
            raise RuntimeError(f"Tablet refused FLASH_LINUX_FAST: {hdr}")
        ready = self.ser.read_line(timeout=30.0)
        if ready != "READY_FAST":
            raise RuntimeError(f"pipa_io recvfast not ready: {ready}")

        chunk_sz = 2 * 1024 * 1024  # 2 MiB
        max_zero_run = 128 * 1024 * 1024  # 128 MiB
        zero_chunk = b"\x00" * chunk_sz

        def _is_zero_block(buf: bytes) -> bool:
            if len(buf) == chunk_sz:
                return buf == zero_chunk
            return buf == (b"\x00" * len(buf))

        pending: Optional[bytes] = None

        def _next_frame(fh) -> Optional[Tuple[int, bytes]]:
            nonlocal pending
            if pending is not None:
                raw = pending
                pending = None
            else:
                raw = fh.read(chunk_sz)
                if not raw:
                    return None

            if _is_zero_block(raw):
                zlen = len(raw)
                while zlen < max_zero_run:
                    nxt = fh.read(chunk_sz)
                    if not nxt:
                        break
                    if _is_zero_block(nxt):
                        zlen += len(nxt)
                    else:
                        pending = nxt
                        break
                wlen = (zlen >> 32) & 0xFFFFFFFF
                olen = zlen & 0xFFFFFFFF
                tag = (~olen) & 0xFFFFFFFF
                frame = b"Z4" + struct.pack(">III", wlen, olen, tag)
                return zlen, frame

            crc = zlib.crc32(raw) & 0xFFFFFFFF
            comp_obj = zlib.compressobj(level=1, wbits=-15)
            comp = comp_obj.compress(raw) + comp_obj.flush()
            if len(comp) < len(raw) * 0.9:
                frame = b"DF" + struct.pack(">III", len(comp), len(raw), crc) + comp
            else:
                frame = b"CK" + struct.pack(">III", len(raw), len(raw), crc) + raw
            return len(raw), frame

        t0 = time.monotonic()
        sent = 0
        with open(root_img, "rb") as f, ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_next_frame, f)
            while True:
                item = fut.result()
                if item is None:
                    break
                raw_len, frame = item
                fut = pool.submit(_next_frame, f)

                for attempt in range(6):
                    self.ser.write_all(frame)
                    ack = self.ser.read_exact(1, timeout=30.0)
                    if ack == b"N":
                        break
                    if ack == b"R" and attempt < 5:
                        continue
                    raise RuntimeError(f"FLASH_LINUX_FAST chunk write aborted at {sent} bytes (ack={ack!r})")

                sent += raw_len
                if progress_cb:
                    el = max(0.05, time.monotonic() - t0)
                    progress_cb(sent, total_bytes, (sent / 1_048_576.0) / el)

        eof_frame = b"CK" + struct.pack(">III", 0, 0, 0)
        self.ser.write_all(eof_frame)
        end_ack = self.ser.read_exact(1, timeout=60.0)
        if end_ack != b"O":
            raise RuntimeError(f"FLASH_LINUX_FAST EOF ack failed: {end_ack!r}")
        reply = self.ser.read_line(timeout=180.0)
        if not reply.startswith("OK FLASHED"):
            raise RuntimeError(f"FLASH_LINUX_FAST verification/e2fsck failed: {reply}")
        return reply

    def reboot(self, mode: str = "bootloader") -> str:
        self.ser.drain()
        self.ser.write_all(f"REBOOT {mode}\n".encode("ascii"))
        try:
            return self.ser.read_line(timeout=5.0)
        except TimeoutError:
            return f"OK REBOOTING {mode}"


# ============================================================================
# ADB / Fastboot & Release Download Manager
# ============================================================================

class ToolRunner:
    def __init__(self, work_dir: Path, log: Callable[[str, str], None]):
        self.work_dir = work_dir
        self.log = log
        self.adb: Optional[str] = None
        self.fastboot: Optional[str] = None
        self.refresh_tools()

    def refresh_tools(self) -> Tuple[Optional[str], Optional[str]]:
        exe = ".exe" if platform.system() == "Windows" else ""
        cand_dirs = [self.work_dir / "tools" / "platform-tools"]
        if platform.system() == "Windows":
            la = os.environ.get("LOCALAPPDATA", "")
            if la:
                cand_dirs.append(Path(la) / "Android" / "Sdk" / "platform-tools")
        else:
            cand_dirs.append(Path.home() / "Android" / "Sdk" / "platform-tools")

        self.adb = shutil.which("adb")
        self.fastboot = shutil.which("fastboot")
        for d in cand_dirs:
            if not self.adb and (d / f"adb{exe}").is_file():
                self.adb = str(d / f"adb{exe}")
            if not self.fastboot and (d / f"fastboot{exe}").is_file():
                self.fastboot = str(d / f"fastboot{exe}")
        return self.adb, self.fastboot

    def ensure_platform_tools(
        self, progress_cb: Optional[Callable[[int, int], None]] = None
    ) -> Tuple[str, str]:
        self.refresh_tools()
        if self.adb and self.fastboot:
            return self.adb, self.fastboot

        sysname = platform.system()
        url = PLATFORM_TOOLS_URLS.get(sysname)
        if not url:
            raise RuntimeError(f"Unsupported OS for auto Platform-Tools download: {sysname}")

        tools_dir = self.work_dir / "tools"
        tools_dir.mkdir(parents=True, exist_ok=True)
        zip_path = tools_dir / "platform-tools.zip"
        self.log("INFO", f"Downloading Google Android Platform Tools ({sysname})...")
        download_file(url, zip_path, progress_cb=progress_cb)
        self.log("INFO", "Extracting Platform Tools...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tools_dir)
        zip_path.unlink(missing_ok=True)

        if sysname != "Windows":
            for bin_name in ("adb", "fastboot"):
                p = tools_dir / "platform-tools" / bin_name
                if p.exists():
                    p.chmod(0o755)

        self.refresh_tools()
        if not (self.adb and self.fastboot):
            raise RuntimeError("Failed to locate adb/fastboot after extracting Platform Tools.")
        self.log("OK", f"Platform Tools ready: {self.fastboot}")
        return self.adb, self.fastboot

    def _run(self, args: List[str], timeout: int = 300) -> subprocess.CompletedProcess:
        creationflags = 0x08000000 if platform.system() == "Windows" else 0  # CREATE_NO_WINDOW
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )

    def adb_devices_detailed(self) -> List[Dict[str, str]]:
        if not self.adb:
            return []
        try:
            res = self._run([self.adb, "devices", "-l"], timeout=6)
            devs: List[Dict[str, str]] = []
            for line in res.stdout.splitlines()[1:]:
                stripped = line.strip()
                if not stripped or stripped.startswith("*"):
                    continue
                parts = stripped.split()
                if len(parts) < 2:
                    continue
                info: Dict[str, str] = {"serial": parts[0], "state": parts[1], "product": "", "model": "", "device": ""}
                for tok in parts[2:]:
                    if ":" in tok:
                        k, v = tok.split(":", 1)
                        info[k] = v
                devs.append(info)
            return devs
        except Exception:
            return []

    def adb_devices(self) -> List[str]:
        return [d["serial"] for d in self.adb_devices_detailed() if d.get("state") == "device"]

    def detect_snapshot(self, fb_cache: Optional[Dict[str, Tuple[str, str]]] = None) -> DeviceSnapshot:
        """Collect complete, fast, zero-false-positive live tablet detection snapshot."""
        self.refresh_tools()
        snap = DeviceSnapshot()
        ports = discover_serial_ports(include_generic_usb=False)
        if ports:
            snap.serial_port = ports[0]

        fb = self.fastboot_devices()
        adb_all = self.adb_devices_detailed()

        if fb:
            ser = fb[0]
            snap.fastboot_serial = ser
            if fb_cache is not None and ser in fb_cache:
                prod, slot = fb_cache[ser]
            else:
                prod = self.fastboot_getvar("product")
                slot = self.fastboot_getvar("current-slot")
                if fb_cache is not None and prod:
                    fb_cache[ser] = (prod, slot)
            snap.fastboot_product = prod
            snap.fastboot_slot = slot
            if prod and not is_pipa_identifier(prod):
                snap.mode = "wrong_device"
                snap.headline = f"Wrong Device ({prod})"
                snap.detail = f"Fastboot {ser} · product={prod} (expected pipa)"
                snap.hint = "Disconnect non-pipa devices before proceeding."
            else:
                snap.mode = "fastboot"
                slot_txt = f" · Slot {slot.upper()}" if slot else ""
                snap.headline = f"Fastboot · Xiaomi Pad 6{slot_txt}"
                snap.detail = f"Serial {ser} · product={prod or 'pipa'}"
                snap.hint = "Ready! You can probe/backup or flash directly from Fastboot."
            return snap

        if snap.serial_port:
            snap.mode = "installer"
            snap.headline = f"Pipa Installer Active ({snap.serial_port})"
            snap.detail = "Zero-TWRP USB Gadget (VID_0525)"
            snap.hint = "RAM-only installer is running on your tablet and ready for probe/backup/provision."
            return snap

        if adb_all:
            d = adb_all[0]
            ser = d["serial"]
            st = d["state"]
            prod = d.get("product", "")
            dev = d.get("device", "")
            model = d.get("model", "")
            snap.adb_serial = ser
            snap.adb_state = st
            snap.adb_product = dev or prod
            snap.adb_model = model
            if st == "device":
                if (dev or prod) and not (is_pipa_identifier(dev) or is_pipa_identifier(prod)):
                    snap.mode = "wrong_device"
                    snap.headline = f"Wrong ADB Device ({dev or prod})"
                    snap.detail = f"{model or ser} (expected pipa)"
                    snap.hint = "Disconnect other Android phones/tablets so only Xiaomi Pad 6 is attached."
                else:
                    snap.mode = "adb"
                    snap.headline = f"Android ADB · Pad 6 ({ser})"
                    snap.detail = f"{model or 'Xiaomi Pad 6'} ({prod or dev or 'pipa'})"
                    snap.hint = "Connected! Ready to reboot to Fastboot or install PipaDualBootSwitcher.apk."
            elif st == "unauthorized":
                snap.mode = "adb_unauth"
                snap.headline = "ADB Unauthorized"
                snap.detail = f"Serial {ser} waiting for permission"
                snap.hint = "Unlock tablet screen and tap 'Allow USB Debugging' (check Always allow)."
            else:
                snap.mode = "adb_offline"
                snap.headline = f"ADB {st.capitalize()} ({ser})"
                snap.detail = "Replug USB cable or toggle USB Debugging"
                snap.hint = "Reconnect cable, or hold Volume Down + Power to enter Fastboot."
            return snap

        drv = _winreg_fastboot_driver_warning()
        if drv:
            snap.mode = "driver_issue"
            snap.driver_warning = drv
            snap.headline = "USB Driver Needed"
            snap.detail = drv
            snap.hint = "Open Windows Settings -> Windows Update -> Advanced options -> Optional updates and install Google/Xiaomi Bootloader Interface."
        return snap

    def fastboot_devices(self) -> List[str]:
        if not self.fastboot:
            return []
        try:
            res = self._run([self.fastboot, "devices"], timeout=10)
            devs = []
            for line in res.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and "fastboot" in parts[1].lower():
                    devs.append(parts[0])
            return devs
        except Exception:
            return []

    def fastboot_getvar(self, var: str) -> str:
        assert self.fastboot
        res = self._run([self.fastboot, "getvar", var], timeout=15)
        combined = res.stdout + "\n" + res.stderr
        for line in combined.splitlines():
            m = re.match(rf"^\s*{re.escape(var)}\s*:\s*(.*)$", line, re.IGNORECASE)
            if m:
                return m.group(1).strip()
        return ""

    def verify_pipa_fastboot(self) -> str:
        prod = self.fastboot_getvar("product")
        assert_product_is_pipa(prod)
        slot = self.fastboot_getvar("current-slot")
        self.log("OK", f"Verified Xiaomi Pad 6 (product={prod}, current-slot={slot or '?'})")
        return slot

    def reboot_adb_to_bootloader(self) -> None:
        assert self.adb
        self.log("INFO", "Rebooting tablet from Android into Fastboot...")
        self._run([self.adb, "reboot", "bootloader"], timeout=15)

    def wait_for_fastboot(self, timeout: int = 45) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            devs = self.fastboot_devices()
            if devs:
                return devs[0]
            time.sleep(1.0)
        raise TimeoutError(
            "Tablet not detected in Fastboot mode. Hold Volume Down + Power until FASTBOOT appears."
        )

    def fastboot_boot_ram(
        self,
        boot_img: Path,
        target_slot: str = "b",
        allow_erase_target_dtbo: bool = True,
    ) -> None:
        assert self.fastboot
        target = (target_slot or "b").strip().lower().lstrip("_")
        if target not in ("a", "b"):
            raise ValueError(f"Invalid target_slot {target_slot!r}; expected 'a' or 'b'.")
        android_slot = opposite_slot(target)
        dtbo_part = f"dtbo_{target}"

        slot = self.verify_pipa_fastboot()
        if slot and slot.strip().lower().lstrip("_") != target:
            self.log(
                "INFO",
                f"Active slot is '{slot}'; switching temporarily to Slot {target.upper()} for mainline fastboot boot "
                f"(Slot {android_slot.upper()} Android stays untouched)...",
            )
            self.fastboot_set_active(target)
        self.log("INFO", f"Booting RAM-only image: {boot_img.name} (does not modify flash)...")
        res = self._run([self.fastboot, "boot", str(boot_img)], timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"fastboot boot failed: {res.stderr.strip() or res.stdout.strip()}")
        self.log("OK", "Installer image booted into RAM. Waiting for USB serial...")

        # Wait up to 11s: exit immediately if VID_0525 serial appears, or retry with erase dtbo_<target_slot>
        # ONLY if tablet truly bounced back into working fastboot after >= 6s.
        if allow_erase_target_dtbo:
            t0 = time.monotonic()
            while time.monotonic() - t0 < 11.0:
                if discover_serial_ports(include_generic_usb=False):
                    return
                if (time.monotonic() - t0) >= 6.0 and self.fastboot_devices():
                    if self.fastboot_getvar("product"):
                        self.log(
                            "WARN",
                            f"Stock {dtbo_part} prevented mainline kernel boot; erasing {dtbo_part} "
                            f"(Slot {target.upper()} only) and retrying RAM boot...",
                        )
                        self.fastboot_erase(dtbo_part)
                        self.fastboot_set_active(target)
                        res2 = self._run([self.fastboot, "boot", str(boot_img)], timeout=60)
                        if res2.returncode != 0:
                            raise RuntimeError(f"fastboot boot retry failed: {res2.stderr.strip() or res2.stdout.strip()}")
                        return
                time.sleep(0.8)

    def wait_for_agent(self, preferred_port: Optional[str] = None, timeout: int = 45) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ports = [preferred_port] if preferred_port else discover_serial_ports(include_generic_usb=True)
            for port in ports:
                if not port:
                    continue
                try:
                    with PipaAgentClient(port, self.log) as client:
                        pong = client.ping(retries=2)
                        self.log("OK", f"Connected to installer agent on {port}: {pong}")
                        return port
                except Exception:
                    pass
            time.sleep(1.0)
        raise TimeoutError(
            "Installer USB serial port did not appear. Check USB cable (data cable, not charge-only)."
        )

    def fastboot_flash(self, partition: str, img: Path) -> None:
        assert self.fastboot
        self.log("INFO", f"Flashing {partition} <- {img.name} ({img.stat().st_size / (1024**2):.1f} MiB)...")
        res = self._run([self.fastboot, "flash", partition, str(img)], timeout=900)
        if res.returncode != 0:
            raise RuntimeError(f"fastboot flash {partition} failed: {res.stderr.strip() or res.stdout.strip()}")
        self.log("OK", f"Flashed {partition} successfully.")

    def fastboot_erase(self, partition: str) -> None:
        assert self.fastboot
        self.log("INFO", f"Erasing {partition}...")
        res = self._run([self.fastboot, "erase", partition], timeout=60)
        if res.returncode != 0:
            raise RuntimeError(f"fastboot erase {partition} failed: {res.stderr.strip() or res.stdout.strip()}")
        self.log("OK", f"Erased {partition}.")

    def fastboot_set_active(self, slot: str) -> None:
        assert self.fastboot
        self.log("INFO", f"Setting active boot slot to '{slot}'...")
        res = self._run([self.fastboot, "set_active", slot], timeout=30)
        if res.returncode != 0:
            raise RuntimeError(f"fastboot set_active {slot} failed: {res.stderr.strip() or res.stdout.strip()}")
        self.log("OK", f"Active slot set to '{slot}'.")

    def fastboot_reboot(self) -> None:
        assert self.fastboot
        self.log("INFO", "Rebooting tablet...")
        self._run([self.fastboot, "reboot"], timeout=30)

    def adb_install_apk(self, apk_path: Path) -> None:
        assert self.adb
        self.log("INFO", f"Installing {apk_path.name} onto Android...")
        res = self._run([self.adb, "install", "-r", str(apk_path)], timeout=120)
        if res.returncode != 0:
            raise RuntimeError(f"adb install failed: {res.stderr.strip() or res.stdout.strip()}")
        self.log("OK", f"Installed {apk_path.name} successfully.")


def fetch_latest_release_info() -> dict:
    req = urllib.request.Request(
        GITHUB_API_LATEST,
        headers={"User-Agent": f"PipaDualBoot/{APP_VERSION}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(
    url: str,
    dest: Path,
    progress_cb: Optional[Callable[[int, int], None]] = None,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.exists() else 0

    headers = {"User-Agent": f"PipaDualBoot/{APP_VERSION}"}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(url, headers=headers)
    try:
        resp = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416:
            part.unlink(missing_ok=True)
            existing = 0
            req = urllib.request.Request(url, headers={"User-Agent": f"PipaDualBoot/{APP_VERSION}"})
            resp = urllib.request.urlopen(req, timeout=60)
        else:
            raise

    with resp:
        is_partial = resp.status == 206
        cl = resp.headers.get("Content-Length")
        total = (existing + int(cl)) if (cl and is_partial) else (int(cl) if cl else 0)
        mode = "ab" if is_partial else "wb"
        downloaded = existing if is_partial else 0

        with open(part, mode) as f:
            while True:
                buf = resp.read(262144)
                if not buf:
                    break
                f.write(buf)
                downloaded += len(buf)
                if progress_cb:
                    progress_cb(downloaded, total)

    part.replace(dest)
    return dest


def extract_fedora_images(
    assets: LocalReleaseAssets,
    extract_dir: Path,
    log: Callable[[str, str], None],
) -> Tuple[Path, Path]:
    if assets.boot_img and assets.root_img and assets.boot_img.is_file() and assets.root_img.is_file():
        return assets.boot_img, assets.root_img

    if not assets.fedora_archive or not assets.fedora_archive.is_file():
        raise FileNotFoundError("No Ubuntu release archive (.zip / .tar.zst) or boot.img+root.img selected.")

    extract_dir.mkdir(parents=True, exist_ok=True)
    arch = assets.fedora_archive
    boot_out = extract_dir / "boot.img"
    root_out = extract_dir / "root.img"

    if boot_out.is_file() and root_out.is_file() and root_out.stat().st_size > 100 * 1024 * 1024:
        log("OK", f"Reusing already-extracted images in {extract_dir}")
        return boot_out, root_out

    log("INFO", f"Extracting {arch.name} into {extract_dir}...")
    if arch.name.lower().endswith(".zip"):
        with zipfile.ZipFile(arch, "r") as zf:
            for info in zf.infolist():
                base = Path(info.filename).name
                if base in ("boot.img", "root.img"):
                    target = extract_dir / base
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                    log("OK", f"Extracted {base} ({target.stat().st_size / (1024**2):.1f} MiB)")
    elif arch.name.lower().endswith(".tar.zst"):
        if not shutil.which("tar"):
            raise RuntimeError("Extracting .tar.zst requires 'tar' and 'zstd' installed in PATH.")
        subprocess.run(["tar", "--zstd", "-xf", str(arch), "-C", str(extract_dir)], check=True)
    else:
        raise RuntimeError(f"Unsupported archive format: {arch.name}")

    if not (boot_out.is_file() and root_out.is_file()):
        raise FileNotFoundError(f"Could not find boot.img and root.img inside {arch.name}.")
    return boot_out, root_out


# ============================================================================
# High-Level Orchestrator Operations (Shared by GUI & CLI)
# ============================================================================

class DualBootOrchestrator:
    def __init__(
        self,
        work_dir: Path,
        log: Callable[[str, str], None],
        progress: Optional[Callable[[float, str], None]] = None,
    ):
        self.work_dir = work_dir
        self.log = log
        self.progress = progress or (lambda pct, msg: None)
        self.tools = ToolRunner(work_dir, log)
        self.probe_info: Optional[ProbeInfo] = None
        self.agent_port: Optional[str] = None
        self.backup_dir: Optional[Path] = None
        self.override_android_slot: Optional[str] = None
        self.android_slot: str = "a"
        self.linux_slot: str = "b"
        self.slot_source: str = "default"

    def resolve_slots(
        self,
        override_android_slot: Optional[str] = None,
        probe: Optional[ProbeInfo] = None,
    ) -> Tuple[str, str, str]:
        ov = override_android_slot if override_android_slot is not None else self.override_android_slot
        p = probe if probe is not None else self.probe_info
        a_slot, l_slot, src = detect_slots(self.tools, probe=p, override_android_slot=ov)
        if src != "default":
            self.android_slot, self.linux_slot, self.slot_source = a_slot, l_slot, src
            return a_slot, l_slot, src
        ov_norm = (ov or "").strip().lower().lstrip("_")
        if self.slot_source != "default" and ov_norm in ("", "auto"):
            return self.android_slot, self.linux_slot, self.slot_source
        self.android_slot, self.linux_slot, self.slot_source = "a", "b", "default"
        return "a", "b", "default"

    def connect_or_boot_agent(
        self,
        installer_boot_img: Optional[Path],
        preferred_port: Optional[str] = None,
        override_android_slot: Optional[str] = None,
    ) -> Tuple[str, ProbeInfo]:
        # 1. First check if the installer agent is ALREADY running on USB serial
        self.progress(10, "Checking for active Pipa Installer USB link...")
        ports = [preferred_port] if preferred_port else discover_serial_ports()
        for p in ports:
            if not p:
                continue
            try:
                with PipaAgentClient(p, self.log) as cli:
                    pong = cli.ping(retries=1)
                    self.log("OK", f"Installer agent already active on {p}: {pong}")
                    info = cli.probe()
                    self.agent_port = p
                    self.probe_info = info
                    a_slot, l_slot, src = self.resolve_slots(override_android_slot=override_android_slot, probe=info)
                    self.log("INFO", f"Detected slots: Android=Slot {a_slot.upper()}, Linux=Slot {l_slot.upper()} (source={src})")
                    self.progress(100, "Connected and probed tablet.")
                    return p, info
            except Exception:
                pass

        # 2. Otherwise ensure Platform Tools and boot pipa-installer-boot.img via fastboot boot
        self.tools.ensure_platform_tools()
        # Capture Android slot from ADB before rebooting into Fastboot
        self.resolve_slots(override_android_slot=override_android_slot)
        if not self.tools.fastboot_devices():
            if self.tools.adb_devices():
                self.progress(25, "Rebooting Android tablet into Fastboot...")
                self.tools.reboot_adb_to_bootloader()
            else:
                self.progress(25, "Waiting for tablet in Fastboot (Vol Down + Power)...")
            self.tools.wait_for_fastboot(timeout=45)

        if not installer_boot_img or not installer_boot_img.is_file():
            raise FileNotFoundError(
                "pipa-installer-boot.img not found. Select a local folder containing it or use Auto-Download."
            )

        a_slot, l_slot, src = self.resolve_slots(override_android_slot=override_android_slot)
        self.progress(50, f"Booting RAM-only pipa-installer-boot.img (Slot {l_slot.upper()})...")
        self.tools.fastboot_boot_ram(installer_boot_img, target_slot=l_slot, allow_erase_target_dtbo=True)
        self.progress(75, "Waiting for USB serial handshake...")
        port = self.tools.wait_for_agent(preferred_port=preferred_port, timeout=45)
        with PipaAgentClient(port, self.log) as cli:
            info = cli.probe()
        self.agent_port = port
        self.probe_info = info
        a_slot, l_slot, src = self.resolve_slots(override_android_slot=override_android_slot, probe=info)
        self.log("INFO", f"Detected slots: Android=Slot {a_slot.upper()}, Linux=Slot {l_slot.upper()} (source={src})")
        self.progress(100, f"Probed {info.disk_gib:.1f} GiB UFS ({len(info.partitions)} partitions).")
        return port, info

    def run_mandatory_backup(
        self,
        out_dir: Optional[Path] = None,
        override_android_slot: Optional[str] = None,
    ) -> Path:
        if not self.agent_port:
            raise RuntimeError("Connect to installer agent first.")
        android_slot, linux_slot, src = self.resolve_slots(override_android_slot=override_android_slot)
        dtbo_target = f"dtbo_{android_slot}"
        boot_target = f"boot_{android_slot}"
        self.log(
            "INFO",
            f"Backing up Android Slot {android_slot.upper()} ({dtbo_target}, {boot_target}); "
            f"Linux slot is {linux_slot.upper()} (source={src})",
        )

        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bdir = out_dir or (self.work_dir / "pipa-backups" / ts)
        bdir.mkdir(parents=True, exist_ok=True)
        manifest: Dict[str, Dict[str, object]] = {}

        targets = [
            ("gpt_sda", "gpt_sda.bin", 0, 10),
            (dtbo_target, f"{dtbo_target}.img", 10, 30),
            (boot_target, f"{boot_target}.img", 30, 100),
        ]
        with PipaAgentClient(self.agent_port, self.log) as cli:
            for target, fname, p_start, p_end in targets:
                self.log("INFO", f"Backing up {target} -> {fname}...")

                def _cb(done: int, total: int, s=p_start, e=p_end, fn=fname) -> None:
                    frac = (done / total) if total > 0 else 1.0
                    pct = s + frac * (e - s)
                    self.progress(pct, f"Backing up {fn} ({done / (1024**2):.1f}/{total / (1024**2):.1f} MiB)")

                nbytes, sha = cli.backup(target, bdir / fname, progress_cb=_cb)
                manifest[fname] = {"bytes": nbytes, "sha256": sha}
                self.log("OK", f"Verified {fname}: {nbytes:,} bytes | SHA-256 {sha[:16]}...")

        (bdir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        self.backup_dir = bdir
        self.progress(100, f"All backups verified in {bdir}")
        return bdir

    def restore_android(self, override_android_slot: Optional[str] = None) -> None:
        self.progress(10, "Checking Platform Tools & current tablet slot...")
        self.tools.ensure_platform_tools()
        ov = override_android_slot if override_android_slot is not None else self.override_android_slot
        ov_norm = (ov or "").strip().lower().lstrip("_")
        if ov_norm and ov_norm != "auto" and ov_norm not in ("a", "b"):
            raise ValueError(f"Invalid override_android_slot {ov!r}; expected 'a', 'b', or 'auto'.")

        # If currently booted in Android, report cleanly if already on target Android slot
        if not self.tools.fastboot_devices() and not discover_serial_ports(include_generic_usb=False) and self.tools.adb_devices():
            assert self.tools.adb
            res = self.tools._run([self.tools.adb, "shell", "getprop", "ro.boot.slot_suffix"], timeout=8)
            suffix = (res.stdout or "").strip().lower().lstrip("_")
            if suffix in ("a", "b"):
                target_slot = ov_norm if ov_norm in ("a", "b") else suffix
                self.android_slot = target_slot
                self.linux_slot = opposite_slot(target_slot)
                self.slot_source = "manual" if ov_norm in ("a", "b") else "adb"
                if suffix == target_slot:
                    self.log("OK", f"Tablet is already booted on Android (Slot {target_slot.upper()}).")
                    self.progress(100, f"Already on Android (Slot {target_slot.upper()}).")
                    return

        # If currently in installer agent, probe (if needed) before rebooting to bootloader
        ports_to_try = [self.agent_port] if self.agent_port else discover_serial_ports(include_generic_usb=False)
        for p in ports_to_try:
            if not p:
                continue
            try:
                self.progress(30, f"Rebooting installer agent ({p}) to Fastboot...")
                with PipaAgentClient(p, self.log) as cli:
                    if self.probe_info is None:
                        try:
                            self.probe_info = cli.probe()
                        except Exception:
                            pass
                    cli.reboot("bootloader")
                self.agent_port = None
                break
            except Exception:
                pass

        if not self.tools.fastboot_devices() and self.tools.adb_devices():
            self.progress(30, "Rebooting tablet into Fastboot...")
            self.tools.reboot_adb_to_bootloader()
        self.progress(55, "Waiting for Fastboot bootloader...")
        self.tools.wait_for_fastboot(timeout=45)
        self.progress(75, "Verifying Xiaomi Pad 6 (pipa)...")
        self.tools.verify_pipa_fastboot()

        if ov_norm in ("a", "b"):
            android_slot, src = ov_norm, "manual"
        elif self.probe_info is not None:
            android_slot, _, src = self.resolve_slots(override_android_slot=ov, probe=self.probe_info)
        elif self.slot_source != "default":
            android_slot, src = self.android_slot, self.slot_source
        else:
            android_slot, src = "a", "default"

        self.progress(88, f"Setting active slot to '{android_slot}' (source={src})...")
        self.tools.fastboot_set_active(android_slot)
        self.progress(95, f"Rebooting into Android (Slot {android_slot.upper()})...")
        self.tools.fastboot_reboot()
        self.log("OK", f"Tablet switched to Slot {android_slot.upper()} (Android / HyperOS) and rebooting!")
        self.progress(100, f"Switched to Android (Slot {android_slot.upper()}) and rebooting.")

    def restore_android_slot_a(self) -> None:
        """Backward-compatible alias for restore_android()."""
        self.restore_android()

    def flash_and_provision(
        self,
        assets: LocalReleaseAssets,
        cfg: FirstBootConfig,
        dry_run: bool = False,
        override_android_slot: Optional[str] = None,
    ) -> None:
        env_text = build_firstboot_env(cfg)

        if dry_run:
            android_slot, linux_slot, slot_source = self.resolve_slots(override_android_slot=override_android_slot)
            boot_target = f"boot_{linux_slot}"
            dtbo_target = f"dtbo_{linux_slot}"
            self.log("INFO", "[DRY-RUN] Validated /etc/pipa-firstboot.env:")
            for line in env_text.splitlines():
                safe = re.sub(r"(PASS\w*=).*", r"\1'***'", line)
                self.log("INFO", f"  {safe}")
            self.log(
                "INFO",
                f"[DRY-RUN] Slot layout: Android=Slot {android_slot.upper()} (untouched), "
                f"Linux=Slot {linux_slot.upper()} (source={slot_source})",
            )
            self.log("INFO", "[DRY-RUN] Would execute:")
            self.log("INFO", "  1. fastboot getvar product == pipa")
            self.log("INFO", f"  2. fastboot flash {boot_target} boot.img")
            self.log("INFO", "  3. fastboot flash linux root.img")
            self.log("INFO", f"  4. fastboot erase {dtbo_target}")
            self.log("INFO", f"  5. fastboot boot pipa-installer-boot.img (Slot {linux_slot.upper()}) -> PROVISION /etc/pipa-firstboot.env")
            self.log("INFO", f"  6. fastboot set_active {linux_slot} && fastboot reboot")
            self.progress(100, "Dry-run plan complete (zero writes made).")
            return

        self.tools.ensure_platform_tools()
        self.progress(5, "Preparing boot.img & root.img...")
        extract_dir = self.work_dir / "extracted"
        boot_img, root_img = extract_fedora_images(assets, extract_dir, self.log)

        # Capture slot info before leaving installer agent or ADB
        if self.agent_port:
            try:
                with PipaAgentClient(self.agent_port, self.log) as cli:
                    if self.probe_info is None:
                        try:
                            self.probe_info = cli.probe()
                        except Exception:
                            pass
                    cli.reboot("bootloader")
                self.agent_port = None
            except Exception:
                pass
        self.resolve_slots(override_android_slot=override_android_slot)
        if not self.tools.fastboot_devices() and self.tools.adb_devices():
            self.tools.reboot_adb_to_bootloader()
        self.progress(15, "Waiting for Fastboot...")
        self.tools.wait_for_fastboot(timeout=45)
        self.tools.verify_pipa_fastboot()

        android_slot, linux_slot, slot_source = self.resolve_slots(override_android_slot=override_android_slot)
        boot_target = f"boot_{linux_slot}"
        dtbo_target = f"dtbo_{linux_slot}"
        self.log(
            "INFO",
            f"Target slot layout: Android=Slot {android_slot.upper()} (untouched), "
            f"Linux=Slot {linux_slot.upper()} (source={slot_source})",
        )

        self.progress(25, f"Flashing {boot_target}...")
        self.tools.fastboot_flash(boot_target, boot_img)

        self.progress(35, f"Erasing {dtbo_target}...")
        self.tools.fastboot_erase(dtbo_target)

        root_bytes = root_img.stat().st_size
        fastboot_safe_limit = 4_000_000_000  # Xiaomi Pad 6 ABL wraps >=4 GiB sparse writes
        need_ram_flash = root_bytes >= fastboot_safe_limit

        if need_ram_flash:
            if not (assets.installer_boot_img and assets.installer_boot_img.is_file()):
                raise RuntimeError(
                    f"root.img is {root_bytes / (1024**3):.2f} GiB (>= 4 GiB Xiaomi Fastboot wraparound limit) "
                    "and pipa-installer-boot.img is missing; cannot safely flash via fastboot."
                )
            self.log(
                "INFO",
                f"root.img is {root_bytes / (1024**3):.2f} GiB (>= 4 GiB ABL limit); "
                "using 64-bit RAM installer USB stream + e2fsck...",
            )
            self.progress(45, "Booting 64-bit RAM installer to flash linux safely...")
            self.tools.fastboot_boot_ram(
                assets.installer_boot_img,
                target_slot=linux_slot,
                allow_erase_target_dtbo=False,
            )
            port = self.tools.wait_for_agent(timeout=45)
            with PipaAgentClient(port, self.log) as cli:
                pong = cli.ping()
                if "CAPS=FLASH64" not in pong and "FLASH64" not in cli.caps:
                    raise RuntimeError(
                        "Loaded pipa-installer-boot.img lacks 64-bit FLASH64 support required for >= 4 GiB root.img. "
                        "Download the latest PipaDualBoot-Installer.zip release."
                    )
                if "FLASHFAST" in pong or "FLASHFAST" in cli.caps:
                    self.log("INFO", f"Using v3 FLASH_LINUX_FAST protocol ({pong})...")
                    res = cli.flash_linux_fast(
                        root_img,
                        progress_cb=lambda d, t, m: self.progress(
                            48 + int((d / max(t, 1)) * 40),
                            f"Streaming linux fast ({d / (1024**2):.0f}/{t / (1024**2):.0f} MiB @ {m:.1f} MB/s)...",
                        ),
                    )
                else:
                    res = cli.flash_linux(
                        root_img,
                        progress_cb=lambda d, t, m: self.progress(
                            48 + int((d / max(t, 1)) * 40),
                            f"Streaming linux 64-bit ({d / (1024**2):.0f}/{t / (1024**2):.0f} MiB @ {m:.1f} MB/s)...",
                        ),
                    )
                self.log("OK", f"Flashed & verified linux ({res})")
                prov = cli.provision(env_text)
                self.log("OK", f"Provisioned /etc/pipa-firstboot.env ({prov})")
                cli.reboot("bootloader")
            self.progress(92, f"Returning to Fastboot to activate Slot {linux_slot.upper()}...")
            self.tools.wait_for_fastboot(timeout=45)
        else:
            self.progress(45, "Flashing linux (root.img — may take 2-4 min)...")
            self.tools.fastboot_flash("linux", root_img)

            if assets.installer_boot_img and assets.installer_boot_img.is_file():
                self.progress(80, "Booting installer RAM image to write Ubuntu account & Wi-Fi...")
                self.tools.fastboot_boot_ram(
                    assets.installer_boot_img,
                    target_slot=linux_slot,
                    allow_erase_target_dtbo=False,
                )
                port = self.tools.wait_for_agent(timeout=45)
                with PipaAgentClient(port, self.log) as cli:
                    res = cli.provision(env_text)
                    self.log("OK", f"Provisioned /etc/pipa-firstboot.env ({res})")
                    cli.reboot("bootloader")
                self.progress(92, f"Returning to Fastboot to activate Slot {linux_slot.upper()}...")
                self.tools.wait_for_fastboot(timeout=45)
            else:
                self.log("WARN", "pipa-installer-boot.img absent; skipping first-boot pre-provisioning (default login: user / 147147).")

        self.progress(96, f"Activating Slot {linux_slot.upper()} & booting Ubuntu 26.04...")
        self.tools.fastboot_set_active(linux_slot)
        self.tools.fastboot_reboot()
        self.progress(100, "Done! Tablet is booting into Ubuntu 26.04.")
        self.log("OK", "All done! Welcome to Ubuntu 26.04 on Xiaomi Pad 6.")


# ============================================================================
# Modern Dark-Mode Desktop GUI (Tkinter / TTK + Custom Canvas Telemetry)
# ============================================================================

def _enable_windows_dark_titlebar(win) -> None:
    if platform.system() != "Windows":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMUTABLE_DARK_MODE (Win11 / Win10 1903+)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def launch_gui(initial_local_path: Optional[Path] = None, initial_installer_boot: Optional[Path] = None) -> int:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except Exception as e:
        print(f"[WARN] Tkinter GUI unavailable ({e}); falling back to CLI mode.", file=sys.stderr)
        return 1

    # Modern Obsidian / Slate Palette (Linear / Fluent Dark inspired)
    BG = "#080C14"
    SIDEBAR_BG = "#0D1320"
    HEADER_BG = "#0B101B"
    CARD_BG = "#11192A"
    CARD_ALT = "#162035"
    INPUT_BG = "#0A101D"
    BORDER = "#1F2C45"
    BORDER_LIGHT = "#2D3E5E"
    ACCENT = "#38BDF8"
    ACCENT_BG = "#0C2D48"
    ACCENT_HOVER = "#0EA5E9"
    INDIGO = "#6366F1"
    SUCCESS = "#10B981"
    SUCCESS_BG = "#063729"
    WARN = "#F59E0B"
    WARN_BG = "#3A2506"
    DANGER = "#EF4444"
    DANGER_BG = "#3B1016"
    TEXT = "#F8FAFC"
    TEXT_SEC = "#CBD5E1"
    MUTED = "#7D8CA3"
    LOG_BG = "#05080F"

    UI_FAMILY = "Segoe UI" if platform.system() == "Windows" else "Helvetica"
    MONO_FAMILY = "Cascadia Mono" if platform.system() == "Windows" else "Monospace"
    FONT_UI = (UI_FAMILY, 10)
    FONT_BOLD = (UI_FAMILY, 10, "bold")
    FONT_H1 = (UI_FAMILY, 16, "bold")
    FONT_H2 = (UI_FAMILY, 11, "bold")
    FONT_SMALL = (UI_FAMILY, 9)
    FONT_XS = (UI_FAMILY, 8)
    FONT_XS_BOLD = (UI_FAMILY, 8, "bold")
    FONT_MONO = (MONO_FAMILY if platform.system() != "Windows" else "Consolas", 9)

    if platform.system() == "Windows":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    root.title(f"{APP_TITLE} — Xiaomi Pad 6 (pipa)")
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    win_w = max(840, min(1120, sw - 60))
    win_h = max(600, min(760, sh - 80))
    root.geometry(f"{win_w}x{win_h}")
    root.minsize(820, 560)
    root.configure(bg=BG)
    _enable_windows_dark_titlebar(root)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=CARD_BG, foreground=TEXT, font=FONT_UI)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD_BG)
    style.configure("TLabel", background=CARD_BG, foreground=TEXT, font=FONT_UI)
    style.configure("TCheckbutton", background=CARD_BG, foreground=TEXT_SEC, font=FONT_UI)
    style.map("TCheckbutton", background=[("active", CARD_BG)], foreground=[("active", TEXT)])
    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground="#04111D",
        font=FONT_BOLD,
        padding=(12, 6),
        borderwidth=0,
    )
    style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#1E293B")], foreground=[("disabled", MUTED)])
    style.configure(
        "Secondary.TButton",
        background=CARD_ALT,
        foreground=TEXT,
        font=FONT_SMALL,
        padding=(10, 6),
        borderwidth=1,
        bordercolor=BORDER_LIGHT,
    )
    style.map("Secondary.TButton", background=[("active", "#23324D")])
    style.configure(
        "Danger.TButton",
        background=DANGER,
        foreground="#FFFFFF",
        font=FONT_BOLD,
        padding=(12, 6),
        borderwidth=0,
    )
    style.map("Danger.TButton", background=[("active", "#DC2626"), ("disabled", "#334155")])
    style.configure(
        "Dark.Vertical.TScrollbar",
        background=CARD_ALT,
        troughcolor=BG,
        bordercolor=BG,
        arrowcolor=MUTED,
        relief="flat",
    )
    style.configure(
        "Horizontal.TProgressbar",
        troughcolor=INPUT_BG,
        background=ACCENT,
        bordercolor=BORDER,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        thickness=8,
    )
    style.configure(
        "TCombobox",
        fieldbackground=INPUT_BG,
        background=CARD_ALT,
        foreground=TEXT,
        selectbackground=ACCENT_BG,
        selectforeground=TEXT,
        arrowcolor=ACCENT,
        bordercolor=BORDER,
    )

    class WizardApp:
        STEP_META = [
            ("Device & Files", "USB link & release assets"),
            ("Safety Backup", "SHA-256 GPT, boot & dtbo"),
            ("Storage Split", "Android & Ubuntu sizing"),
            ("Ubuntu Account", "User, hostname & Wi-Fi"),
            ("Flash & Boot", "Provision & boot Linux slot"),
        ]

        def __init__(self) -> None:
            self.script_dir = Path(__file__).resolve().parent
            self.work_dir = Path.cwd()
            self.ui_queue: queue.Queue = queue.Queue()
            self.busy = False
            self.current_step = 0
            self.step_done = [False, False, False, False, False]
            self._fb_cache: Dict[str, Tuple[str, str]] = {}
            self._last_mode: Optional[str] = None
            self._none_streak: int = 0
            self._poll_inflight = False

            self.orch = DualBootOrchestrator(
                work_dir=self.work_dir,
                log=self.enqueue_log,
                progress=self.enqueue_progress,
            )

            # Release asset state
            self.release_mode = tk.StringVar(value="local")
            default_local = str(initial_local_path) if initial_local_path else ""
            self.local_path_var = tk.StringVar(value=default_local)
            self.assets = discover_local_assets(initial_local_path, script_dir=self.script_dir)
            if initial_installer_boot and initial_installer_boot.is_file():
                self.assets.installer_boot_img = initial_installer_boot

            # Backup & storage state
            self.skip_backup_var = tk.BooleanVar(value=False)
            self.skip_repart_var = tk.BooleanVar(value=False)
            self.include_esp_var = tk.BooleanVar(value=True)
            self.fedora_gib_var = tk.IntVar(value=64)
            self.fedora_max_gib = 180
            self.confirm_repart_var = tk.StringVar(value="")

            # Account state
            self.detected_tz = detect_pc_iana_timezone()
            self.user_var = tk.StringVar(value="user")
            self.pass_var = tk.StringVar(value="147147")
            self.root_pass_var = tk.StringVar(value="ubuntu")
            self.host_var = tk.StringVar(value="pipa-ubuntu")
            self.tz_var = tk.StringVar(value=self.detected_tz)
            self.autologin_var = tk.BooleanVar(value=False)
            self.wifi_ssid_var = tk.StringVar(value="")
            self.wifi_pass_var = tk.StringVar(value="")
            self.show_pass_var = tk.BooleanVar(value=False)

            self._build_layout()
            self._auto_check_initial_files()
            self._poll_queue()
            self._start_auto_device_monitor()

        # --- Thread-safe UI Queue ---
        def enqueue_log(self, level: str, msg: str) -> None:
            self.ui_queue.put(("log", level, msg))

        def enqueue_progress(self, pct: float, msg: str) -> None:
            self.ui_queue.put(("progress", pct, msg))

        def enqueue_call(self, fn: Callable[[], None]) -> None:
            self.ui_queue.put(("call", fn))

        def _poll_queue(self) -> None:
            try:
                while True:
                    item = self.ui_queue.get_nowait()
                    kind = item[0]
                    if kind == "log":
                        self._append_log(item[1], item[2])
                    elif kind == "progress":
                        pct = max(0.0, min(100.0, item[1]))
                        self.progress_bar["value"] = pct
                        self.status_label.configure(text=item[2])
                        self.pct_label.configure(text=f"{pct:3.0f}%" if pct > 0 else "")
                    elif kind == "call":
                        item[1]()
            except queue.Empty:
                pass
            root.after(70, self._poll_queue)

        def run_bg(self, label: str, fn: Callable[[], None], on_done: Optional[Callable[[], None]] = None) -> None:
            if self.busy:
                messagebox.showinfo(APP_TITLE, "Another operation is currently running. Please wait.")
                return
            self.busy = True
            self.enqueue_progress(2, label)

            def _worker() -> None:
                try:
                    fn()
                    if on_done:
                        self.enqueue_call(on_done)
                except Exception as e:
                    self.enqueue_log("ERR", str(e))
                    self.enqueue_progress(0, f"Error: {e}")
                    self.enqueue_call(lambda err=str(e): messagebox.showerror(APP_TITLE, err))
                finally:
                    self.enqueue_call(lambda: setattr(self, "busy", False))

            threading.Thread(target=_worker, daemon=True).start()

        # --- UI Primitives ---
        def _pill(self, parent: tk.Widget, text: str, fg: str, bg: str) -> tk.Label:
            return tk.Label(
                parent, text=f" {text} ", bg=bg, fg=fg,
                font=FONT_XS_BOLD, padx=6, pady=2
            )

        def _make_card(self, parent: tk.Widget, title: str, subtitle: str = "", right_widget_fn: Optional[Callable[[tk.Frame], None]] = None) -> tk.Frame:
            card = tk.Frame(parent, bg=CARD_BG, padx=16, pady=12, highlightbackground=BORDER, highlightthickness=1)
            card.pack(fill="x", pady=(0, 10))
            hdr = tk.Frame(card, bg=CARD_BG)
            hdr.pack(fill="x", pady=(0, 6 if subtitle else 8))
            hdr.columnconfigure(0, weight=1)
            left = tk.Frame(hdr, bg=CARD_BG)
            left.grid(row=0, column=0, sticky="ew", padx=(0, 10))
            tk.Label(left, text=title, bg=CARD_BG, fg=TEXT, font=FONT_H2, anchor="w").pack(fill="x")
            if subtitle:
                sub_lbl = tk.Label(left, text=subtitle, bg=CARD_BG, fg=MUTED, font=FONT_SMALL, justify="left", anchor="w", wraplength=520)
                sub_lbl.pack(fill="x", pady=(2, 0))
                left.bind("<Configure>", lambda e, l=sub_lbl: l.configure(wraplength=max(260, e.width - 6)))
            if right_widget_fn:
                rbox = tk.Frame(hdr, bg=CARD_BG)
                rbox.grid(row=0, column=1, sticky="ne")
                right_widget_fn(rbox)
            return card

        def _styled_entry(self, parent: tk.Widget, textvariable: tk.StringVar, show: str = "", width: int = 0) -> tk.Entry:
            kw = dict(
                textvariable=textvariable, bg=INPUT_BG, fg=TEXT,
                insertbackground=ACCENT, relief="flat", font=FONT_UI,
                highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
                show=show,
            )
            if width:
                kw["width"] = width
            return tk.Entry(parent, **kw)

        # --- Main Layout ---
        def _build_layout(self) -> None:
            main = tk.Frame(root, bg=BG)
            main.pack(fill="both", expand=True)

            # Left Sidebar
            sidebar = tk.Frame(main, bg=SIDEBAR_BG, width=236)
            sidebar.pack(side="left", fill="y")
            sidebar.pack_propagate(False)
            tk.Frame(main, bg=BORDER, width=1).pack(side="left", fill="y")

            brand = tk.Frame(sidebar, bg=SIDEBAR_BG, padx=16, pady=14)
            brand.pack(fill="x")
            title_row = tk.Frame(brand, bg=SIDEBAR_BG)
            title_row.pack(fill="x")
            tk.Label(title_row, text="PIPA", bg=SIDEBAR_BG, fg=TEXT, font=(UI_FAMILY, 12, "bold")).pack(side="left")
            tk.Label(title_row, text=" DUALBOOT", bg=SIDEBAR_BG, fg=ACCENT, font=(UI_FAMILY, 12, "bold")).pack(side="left")
            ver_pill = tk.Label(title_row, text=f"v{APP_VERSION}", bg=CARD_ALT, fg=MUTED, font=FONT_XS_BOLD, padx=5, pady=1)
            ver_pill.pack(side="right", pady=1)
            tk.Label(brand, text="Xiaomi Pad 6 · Ubuntu 26.04", bg=SIDEBAR_BG, fg=MUTED, font=FONT_XS).pack(anchor="w", pady=(2, 0))

            tk.Frame(sidebar, bg=BORDER, height=1).pack(fill="x", padx=16, pady=(0, 8))

            # Sidebar Step Navigation Cards
            self.step_cards: List[dict] = []
            nav_wrap = tk.Frame(sidebar, bg=SIDEBAR_BG, padx=12, pady=4)
            nav_wrap.pack(fill="x")
            for idx, (title, desc) in enumerate(self.STEP_META):
                row = tk.Frame(nav_wrap, bg=SIDEBAR_BG, cursor="hand2")
                row.pack(fill="x", pady=3)
                bar = tk.Frame(row, bg=SIDEBAR_BG, width=3)
                bar.pack(side="left", fill="y")
                inner = tk.Frame(row, bg=SIDEBAR_BG, padx=10, pady=8)
                inner.pack(side="left", fill="both", expand=True)
                badge = tk.Label(inner, text=f"{idx + 1}", width=2, bg=CARD_ALT, fg=TEXT_SEC, font=FONT_XS_BOLD, pady=2)
                badge.pack(side="left", padx=(0, 10))
                txt_box = tk.Frame(inner, bg=SIDEBAR_BG)
                txt_box.pack(side="left", fill="x", expand=True)
                lbl_t = tk.Label(txt_box, text=title, bg=SIDEBAR_BG, fg=TEXT, font=FONT_BOLD, anchor="w")
                lbl_t.pack(fill="x")
                lbl_d = tk.Label(txt_box, text=desc, bg=SIDEBAR_BG, fg=MUTED, font=FONT_XS, anchor="w")
                lbl_d.pack(fill="x")

                for w in (row, bar, inner, badge, txt_box, lbl_t, lbl_d):
                    w.bind("<Button-1>", lambda _e, i=idx: self.show_step(i))

                self.step_cards.append({
                    "row": row, "bar": bar, "inner": inner, "badge": badge,
                    "txt_box": txt_box, "title": lbl_t, "desc": lbl_d,
                })

            tk.Frame(sidebar, bg=SIDEBAR_BG).pack(fill="both", expand=True)

            # Sidebar Live Telemetry Card
            dev_box = tk.Frame(sidebar, bg=CARD_BG, padx=12, pady=12, highlightbackground=BORDER, highlightthickness=1)
            dev_box.pack(fill="x", padx=12, pady=(0, 12))
            dev_hdr = tk.Frame(dev_box, bg=CARD_BG)
            dev_hdr.pack(fill="x")
            tk.Label(dev_hdr, text="LIVE USB MONITOR", bg=CARD_BG, fg=MUTED, font=FONT_XS_BOLD).pack(side="left")
            self.sb_live_dot = tk.Label(dev_hdr, text="● AUTO", bg=CARD_BG, fg=SUCCESS, font=FONT_XS_BOLD)
            self.sb_live_dot.pack(side="right")

            self.sb_headline = tk.Label(dev_box, text="Scanning USB...", bg=CARD_BG, fg=WARN, font=FONT_BOLD, wraplength=184, justify="left", anchor="w")
            self.sb_headline.pack(fill="x", pady=(6, 2))
            self.sb_detail = tk.Label(dev_box, text="Checking ADB, Fastboot & USB Serial", bg=CARD_BG, fg=MUTED, font=FONT_XS, wraplength=184, justify="left", anchor="w")
            self.sb_detail.pack(fill="x", pady=(0, 10))

            scan_wrap = tk.Frame(dev_box, bg=CARD_ALT, highlightbackground=BORDER_LIGHT, highlightthickness=1)
            scan_wrap.pack(fill="x", pady=(0, 7))
            tk.Button(
                scan_wrap, text="Scan Tablet", bg=CARD_ALT, fg=TEXT, activebackground="#23324D",
                activeforeground=TEXT, relief="flat", bd=0, padx=10, pady=6,
                font=FONT_SMALL, cursor="hand2",
                command=lambda: self.refresh_device_status(manual=True)
            ).pack(fill="x")

            restore_wrap = tk.Frame(dev_box, bg=WARN_BG, highlightbackground="#784C0C", highlightthickness=1)
            restore_wrap.pack(fill="x")
            tk.Button(
                restore_wrap, text="Restore Android", bg=WARN_BG, fg=WARN, activebackground="#4F3308",
                activeforeground=WARN, relief="flat", bd=0, padx=10, pady=6,
                font=FONT_SMALL, cursor="hand2",
                command=self.on_restore_android
            ).pack(fill="x")

            # Right Workspace
            right = tk.Frame(main, bg=BG)
            right.pack(side="left", fill="both", expand=True)

            # Top Telemetry Header Strip
            top_bar = tk.Frame(right, bg=HEADER_BG, padx=20, pady=10)
            top_bar.pack(fill="x", side="top")
            top_bar.columnconfigure(0, weight=1)
            tk.Frame(right, bg=BORDER, height=1).pack(fill="x", side="top")

            top_left = tk.Frame(top_bar, bg=HEADER_BG)
            top_left.grid(row=0, column=0, sticky="w", padx=(0, 12))
            self.hdr_step_title = tk.Label(top_left, text="Step 1 · Device & Files", bg=HEADER_BG, fg=TEXT, font=FONT_H1)
            self.hdr_step_title.pack(anchor="w")
            self.hdr_step_sub = tk.Label(top_left, text="Connect your Xiaomi Pad 6 and select or download Ubuntu 26.04", bg=HEADER_BG, fg=MUTED, font=FONT_SMALL)
            self.hdr_step_sub.pack(anchor="w")

            pills_box = tk.Frame(top_bar, bg=HEADER_BG)
            pills_box.grid(row=0, column=1, sticky="e")
            self.chip_adb = self._pill(pills_box, "ADB: OFF", MUTED, CARD_ALT)
            self.chip_adb.pack(side="left", padx=2)
            self.chip_fb = self._pill(pills_box, "FASTBOOT: OFF", MUTED, CARD_ALT)
            self.chip_fb.pack(side="left", padx=2)
            self.chip_ser = self._pill(pills_box, "SERIAL: OFF", MUTED, CARD_ALT)
            self.chip_ser.pack(side="left", padx=(2, 0))

            # Pack bottom navigation/progress & console FIRST so they NEVER clip on small/minimized windows!
            self.bottom_bar = tk.Frame(right, bg=SIDEBAR_BG, padx=20, pady=9, highlightbackground=BORDER, highlightthickness=1)
            self.bottom_bar.pack(fill="x", side="bottom")

            prog_row = tk.Frame(self.bottom_bar, bg=SIDEBAR_BG)
            prog_row.pack(fill="x", pady=(0, 5))
            self.status_label = tk.Label(prog_row, text="Ready.", bg=SIDEBAR_BG, fg=TEXT_SEC, font=FONT_SMALL, anchor="w")
            self.status_label.pack(side="left", fill="x", expand=True)
            self.pct_label = tk.Label(prog_row, text="", bg=SIDEBAR_BG, fg=ACCENT, font=FONT_XS_BOLD)
            self.pct_label.pack(side="right")

            self.progress_bar = ttk.Progressbar(self.bottom_bar, mode="determinate", style="Horizontal.TProgressbar")
            self.progress_bar.pack(fill="x", pady=(0, 7))

            nav_row = tk.Frame(self.bottom_bar, bg=SIDEBAR_BG)
            nav_row.pack(fill="x")
            self.log_visible = tk.BooleanVar(value=True)
            tk.Checkbutton(
                nav_row, text="Live Console", variable=self.log_visible, command=self._toggle_log,
                bg=SIDEBAR_BG, fg=TEXT_SEC, selectcolor=INPUT_BG, activebackground=SIDEBAR_BG,
                activeforeground=TEXT, font=FONT_SMALL, relief="flat", highlightthickness=0
            ).pack(side="left")

            tk.Button(
                nav_row, text="Clear", bg=CARD_ALT, fg=MUTED, relief="flat", padx=8, pady=2,
                font=FONT_XS, cursor="hand2", command=self._clear_log
            ).pack(side="left", padx=(10, 4))
            tk.Button(
                nav_row, text="Copy Log", bg=CARD_ALT, fg=MUTED, relief="flat", padx=8, pady=2,
                font=FONT_XS, cursor="hand2", command=self._copy_log
            ).pack(side="left")

            self.btn_back = ttk.Button(nav_row, text="←  Back", style="Secondary.TButton", command=self.prev_step)
            self.btn_back.pack(side="right", padx=(8, 0))
            self.btn_next = ttk.Button(nav_row, text="Next  →", style="Accent.TButton", command=self.next_step)
            self.btn_next.pack(side="right")

            # Collapsible Console Drawer (packed BEFORE scroll workspace so height stays pinned)
            self.log_frame = tk.Frame(right, bg=LOG_BG, height=92, highlightbackground=BORDER, highlightthickness=1)
            self.log_frame.pack(fill="x", side="bottom", padx=20, pady=(0, 6))
            self.log_frame.pack_propagate(False)
            self.log_text = tk.Text(
                self.log_frame, bg=LOG_BG, fg=TEXT, font=FONT_MONO, relief="flat",
                wrap="word", state="disabled", padx=10, pady=5
            )
            self.log_text.pack(fill="both", expand=True)
            self.log_text.tag_configure("INFO", foreground="#94A3B8")
            self.log_text.tag_configure("OK", foreground=SUCCESS)
            self.log_text.tag_configure("WARN", foreground=WARN)
            self.log_text.tag_configure("ERR", foreground=DANGER)

            # Scrollable Page Viewport (fills remaining center area cleanly)
            self.scroll_wrap = tk.Frame(right, bg=BG)
            self.scroll_wrap.pack(fill="both", expand=True)
            self.page_canvas = tk.Canvas(self.scroll_wrap, bg=BG, highlightthickness=0, bd=0)
            self.page_vbar = ttk.Scrollbar(
                self.scroll_wrap, orient="vertical", command=self.page_canvas.yview,
                style="Dark.Vertical.TScrollbar"
            )
            self.page_canvas.configure(yscrollcommand=self.page_vbar.set)
            self.page_vbar.pack(side="right", fill="y")
            self.page_canvas.pack(side="left", fill="both", expand=True)

            self.pages_container = tk.Frame(self.page_canvas, bg=BG, padx=20, pady=12)
            self._canvas_win = self.page_canvas.create_window((0, 0), window=self.pages_container, anchor="nw")

            def _sync_scroll(_e=None) -> None:
                self.page_canvas.configure(scrollregion=self.page_canvas.bbox("all"))

            def _sync_width(e) -> None:
                self.page_canvas.itemconfigure(self._canvas_win, width=e.width)

            self.pages_container.bind("<Configure>", _sync_scroll)
            self.page_canvas.bind("<Configure>", _sync_width)

            def _on_wheel(e) -> None:
                # Only scroll if content overflows viewport
                first, last = self.page_canvas.yview()
                if first <= 0.0 and last >= 1.0:
                    return
                if platform.system() == "Darwin":
                    self.page_canvas.yview_scroll(int(-1 * e.delta), "units")
                else:
                    self.page_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

            root.bind_all("<MouseWheel>", _on_wheel)

            self.pages = [
                self._build_step1_device_release(),
                self._build_step2_backup(),
                self._build_step3_storage(),
                self._build_step4_account(),
                self._build_step5_flash(),
            ]

            self.show_step(0)

        def _toggle_log(self) -> None:
            if self.log_visible.get():
                self.log_frame.pack(fill="x", side="bottom", padx=20, pady=(0, 6), before=self.scroll_wrap)
            else:
                self.log_frame.pack_forget()

        def _clear_log(self) -> None:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

        def _copy_log(self) -> None:
            txt = self.log_text.get("1.0", "end").strip()
            root.clipboard_clear()
            root.clipboard_append(txt)
            self.status_label.configure(text="Copied console log to clipboard.")

        def _append_log(self, level: str, msg: str) -> None:
            ts = datetime.datetime.now().strftime("%H:%M:%S")
            self.log_text.configure(state="normal")
            self.log_text.insert("end", f"[{ts}] [{level:<4}] {msg}\n", level if level in ("INFO", "OK", "WARN", "ERR") else "INFO")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        # --- Step 1: Device Detection & Release Source ---
        def _build_step1_device_release(self) -> tk.Frame:
            page = tk.Frame(self.pages_container, bg=BG)

            # Card A: Live Tablet & Tools Detection
            dcard = self._make_card(
                page,
                "Tablet Connection & USB Diagnostics",
                "Real-time detection for Android ADB, Fastboot Bootloader, and Zero-TWRP USB Serial.",
                right_widget_fn=lambda hdr: ttk.Button(
                    hdr, text="Install Tools", style="Secondary.TButton", command=self.on_install_tools
                ).pack(side="right"),
            )

            diag_grid = tk.Frame(dcard, bg=CARD_BG)
            diag_grid.pack(fill="x", pady=(2, 6))
            diag_grid.columnconfigure(0, weight=1, uniform="diag")
            diag_grid.columnconfigure(1, weight=1, uniform="diag")

            def _diag_tile(col: int, row: int, label: str) -> Tuple[tk.Label, tk.Label]:
                box = tk.Frame(diag_grid, bg=INPUT_BG, padx=10, pady=7, highlightbackground=BORDER, highlightthickness=1)
                box.grid(row=row, column=col, sticky="ew", padx=(0 if col == 0 else 5, 5 if col == 0 else 0), pady=3)
                top = tk.Frame(box, bg=INPUT_BG)
                top.pack(fill="x")
                tk.Label(top, text=label, bg=INPUT_BG, fg=MUTED, font=FONT_XS_BOLD).pack(side="left")
                pill = self._pill(top, "WAITING", MUTED, CARD_ALT)
                pill.pack(side="right")
                val = tk.Label(box, text="Not detected", bg=INPUT_BG, fg=TEXT_SEC, font=FONT_SMALL, anchor="w")
                val.pack(fill="x", pady=(3, 0))
                return pill, val

            self.d1_adb_pill, self.d1_adb_val = _diag_tile(0, 0, "ANDROID (ADB)")
            self.d1_fb_pill, self.d1_fb_val = _diag_tile(1, 0, "FASTBOOT BOOTLOADER")
            self.d1_ser_pill, self.d1_ser_val = _diag_tile(0, 1, "INSTALLER SERIAL (VID_0525)")
            self.d1_tools_pill, self.d1_tools_val = _diag_tile(1, 1, "PLATFORM TOOLS")

            self.d1_hint_bar = tk.Label(
                dcard, text="Tip: Enable USB Debugging in Android, OR hold Volume Down + Power to enter Fastboot.",
                bg=CARD_ALT, fg=TEXT_SEC, font=FONT_SMALL, padx=10, pady=6, anchor="w", justify="left", wraplength=540
            )
            self.d1_hint_bar.pack(fill="x", pady=(5, 0))
            dcard.bind("<Configure>", lambda e: self.d1_hint_bar.configure(wraplength=max(260, e.width - 52)))

            # Card B: Ubuntu 26.04 Release Source
            rcard = self._make_card(
                page,
                "Ubuntu 26.04 Release Files",
                "Already downloaded the release? Browse to your .zip or folder — or download from GitHub.",
                right_widget_fn=lambda hdr: ttk.Button(
                    hdr, text="Auto-Scan PC", style="Secondary.TButton", command=self.on_rescan_files
                ).pack(side="right"),
            )

            # Symmetric equal-width Segmented Mode Switcher
            seg = tk.Frame(rcard, bg=INPUT_BG, padx=4, pady=4, highlightbackground=BORDER, highlightthickness=1)
            seg.pack(fill="x", pady=(0, 8))
            seg.columnconfigure(0, weight=1, uniform="seg")
            seg.columnconfigure(1, weight=1, uniform="seg")
            self.seg_local_btn = tk.Button(
                seg, text="Local Release (.zip / Folder)", relief="flat", bd=0,
                font=FONT_BOLD, pady=5, cursor="hand2", command=lambda: self._set_release_mode("local")
            )
            self.seg_local_btn.grid(row=0, column=0, sticky="ew", padx=(0, 2))
            self.seg_gh_btn = tk.Button(
                seg, text="Auto-Download from GitHub", relief="flat", bd=0,
                font=FONT_BOLD, pady=5, cursor="hand2", command=lambda: self._set_release_mode("github")
            )
            self.seg_gh_btn.grid(row=0, column=1, sticky="ew", padx=(2, 0))

            # Local Path Row
            self.local_frame = tk.Frame(rcard, bg=CARD_BG)
            self.local_frame.pack(fill="x", pady=(2, 8))
            self._styled_entry(self.local_frame, self.local_path_var).pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
            ttk.Button(self.local_frame, text="Browse Zip...", style="Secondary.TButton", command=self.on_browse_zip).pack(side="left", padx=(0, 5))
            ttk.Button(self.local_frame, text="Browse Folder...", style="Secondary.TButton", command=self.on_browse_folder).pack(side="left")

            # GitHub Download Row
            self.github_frame = tk.Frame(rcard, bg=CARD_BG)
            self.gh_info_lbl = tk.Label(
                self.github_frame, text=f"Source: github.com/{GITHUB_REPO}/releases/latest",
                bg=CARD_BG, fg=TEXT_SEC, font=FONT_SMALL
            )
            self.gh_info_lbl.pack(side="left", fill="x", expand=True)
            ttk.Button(self.github_frame, text="Download Latest Release", style="Accent.TButton", command=self.on_download_release).pack(side="right")

            # Styled Responsive Asset Readiness Matrix
            self.asset_matrix = tk.Frame(rcard, bg=INPUT_BG, padx=10, pady=7, highlightbackground=BORDER, highlightthickness=1)
            self.asset_matrix.pack(fill="x")
            self.asset_matrix.columnconfigure(2, weight=1)
            self.asset_rows: Dict[str, Tuple[tk.Label, tk.Label]] = {}
            for r_idx, (key, title) in enumerate((
                ("fedora", "Ubuntu 26.04"),
                ("installer", "Installer Boot"),
                ("apk", "DualBoot APK"),
            )):
                tk.Label(self.asset_matrix, text=title, bg=INPUT_BG, fg=TEXT, font=FONT_SMALL, anchor="w").grid(
                    row=r_idx, column=0, sticky="w", padx=(0, 10), pady=3
                )
                pill = self._pill(self.asset_matrix, "MISSING", MUTED, CARD_ALT)
                pill.grid(row=r_idx, column=1, sticky="w", padx=(0, 10), pady=3)
                info_l = tk.Label(self.asset_matrix, text="Not selected", bg=INPUT_BG, fg=MUTED, font=FONT_MONO, anchor="w")
                info_l.grid(row=r_idx, column=2, sticky="ew", pady=3)
                self.asset_rows[key] = (pill, info_l)

            self._update_release_mode_ui()
            return page

        def _set_release_mode(self, mode: str) -> None:
            self.release_mode.set(mode)
            self._update_release_mode_ui()

        def _update_release_mode_ui(self) -> None:
            mode = self.release_mode.get()
            if mode == "local":
                self.seg_local_btn.configure(bg=ACCENT_BG, fg=ACCENT)
                self.seg_gh_btn.configure(bg=INPUT_BG, fg=MUTED)
                self.github_frame.pack_forget()
                self.local_frame.pack(fill="x", pady=(2, 8), before=self.asset_matrix)
            else:
                self.seg_gh_btn.configure(bg=ACCENT_BG, fg=ACCENT)
                self.seg_local_btn.configure(bg=INPUT_BG, fg=MUTED)
                self.local_frame.pack_forget()
                self.github_frame.pack(fill="x", pady=(2, 8), before=self.asset_matrix)
            self._refresh_assets_summary()

        def _scan_common_download_dirs(self) -> None:
            cand_dirs = [
                self.script_dir,
                self.work_dir / "downloads",
                self.work_dir / "scratch",
                self.script_dir.parent / "scratch",
                Path.home() / "Downloads",
                Path.home() / "Downloads" / "Compressed",
                Path.home() / "Downloads" / "Programs",
                Path.home() / "Desktop",
            ]
            best_arch: Optional[Path] = None
            best_inst: Optional[Path] = self.assets.installer_boot_img if (self.assets.installer_boot_img and self.assets.installer_boot_img.is_file()) else None
            best_apk: Optional[Path] = None

            apk_dbg = self.script_dir.parent / "dualboot-apk" / "app" / "build" / "outputs" / "apk" / "debug"
            if apk_dbg.is_dir():
                cand_dirs.append(apk_dbg)

            for d in cand_dirs:
                if not d.is_dir():
                    continue
                found = discover_local_assets(d, script_dir=self.script_dir)
                if not best_arch and (found.fedora_archive or (found.boot_img and found.root_img)):
                    best_arch = found.fedora_archive or d
                if not best_inst and found.installer_boot_img:
                    best_inst = found.installer_boot_img
                if not best_apk and found.dualboot_apk:
                    best_apk = found.dualboot_apk

            if best_arch and not self.local_path_var.get():
                self.local_path_var.set(str(best_arch))
            self._refresh_assets_summary()
            if not self.assets.installer_boot_img and best_inst:
                self.assets.installer_boot_img = best_inst
            if not self.assets.dualboot_apk and best_apk:
                self.assets.dualboot_apk = best_apk
            self._render_asset_rows()

        def _auto_check_initial_files(self) -> None:
            self._scan_common_download_dirs()

        def on_rescan_files(self) -> None:
            self.local_path_var.set("")
            self._scan_common_download_dirs()
            self.enqueue_log("INFO", "Scanned Downloads, Compressed, Desktop, and workspace for release assets.")

        def _refresh_assets_summary(self) -> None:
            p_str = self.local_path_var.get().strip()
            sel = Path(p_str) if p_str else None
            kept_inst = self.assets.installer_boot_img if (self.assets.installer_boot_img and self.assets.installer_boot_img.is_file()) else None
            if sel and sel.exists():
                self.assets = discover_local_assets(sel, script_dir=self.script_dir)
            else:
                self.assets = discover_local_assets(None, script_dir=self.script_dir)
            if not self.assets.installer_boot_img and kept_inst:
                self.assets.installer_boot_img = kept_inst
            self._render_asset_rows()

        def _render_asset_rows(self) -> None:
            def _set_row(key: str, ok: bool, optional: bool, detail: str) -> None:
                pill, lbl = self.asset_rows[key]
                if ok:
                    pill.configure(text=" READY ", fg=SUCCESS, bg=SUCCESS_BG)
                    lbl.configure(text=detail, fg=TEXT_SEC)
                elif optional:
                    pill.configure(text=" OPTIONAL ", fg=MUTED, bg=CARD_ALT)
                    lbl.configure(text=detail, fg=MUTED)
                else:
                    pill.configure(text=" NEEDED ", fg=WARN, bg=WARN_BG)
                    lbl.configure(text=detail, fg=WARN)

            if self.assets.fedora_archive and self.assets.fedora_archive.is_file():
                mb = self.assets.fedora_archive.stat().st_size / (1024 ** 2)
                _set_row("fedora", True, False, f"{self.assets.fedora_archive.name}  ({mb:,.1f} MiB)")
            elif self.assets.boot_img and self.assets.root_img:
                mb = self.assets.root_img.stat().st_size / (1024 ** 2)
                _set_row("fedora", True, False, f"boot.img + root.img  ({mb:,.1f} MiB)")
            else:
                _set_row("fedora", False, False, "Browse to your pipa-ubuntu-*.zip or click Download")

            if self.assets.installer_boot_img and self.assets.installer_boot_img.is_file():
                mb = self.assets.installer_boot_img.stat().st_size / (1024 ** 2)
                _set_row("installer", True, False, f"{self.assets.installer_boot_img.name}  ({mb:.1f} MiB)")
            else:
                _set_row("installer", False, False, "Not found yet (included in PipaDualBoot-Installer.zip)")

            if self.assets.dualboot_apk and self.assets.dualboot_apk.is_file():
                mb = self.assets.dualboot_apk.stat().st_size / (1024 ** 2)
                _set_row("apk", True, True, f"{self.assets.dualboot_apk.name}  ({mb:.1f} MiB)")
            else:
                _set_row("apk", False, True, "Optional Android 1-tap switcher APK")

            has_fedora = bool(self.assets.fedora_archive or (self.assets.boot_img and self.assets.root_img))
            self.step_done[0] = has_fedora
            self._refresh_sidebar()

        def on_browse_zip(self) -> None:
            f = filedialog.askopenfilename(
                title="Select Downloaded Ubuntu 26.04 Release Archive",
                filetypes=[("Ubuntu Release Archives", "*.zip *.tar.zst"), ("All Files", "*.*")],
            )
            if f:
                self.release_mode.set("local")
                self.local_path_var.set(f)
                self._update_release_mode_ui()
                self.enqueue_log("OK", f"Selected release archive: {f}")

        def on_browse_folder(self) -> None:
            d = filedialog.askdirectory(title="Select Folder Containing Downloaded Release Files")
            if d:
                self.release_mode.set("local")
                self.local_path_var.set(d)
                self._update_release_mode_ui()
                self.enqueue_log("OK", f"Selected release folder: {d}")

        def on_install_tools(self) -> None:
            def _task() -> None:
                adb, fb = self.orch.tools.ensure_platform_tools(
                    progress_cb=lambda d, t: self.enqueue_progress((d / t * 100) if t else 50, "Downloading Platform Tools...")
                )
                self.enqueue_progress(100, f"Platform Tools ready: {fb}")

            self.run_bg("Installing Google Android Platform Tools...", _task, on_done=lambda: self.refresh_device_status(manual=True))

        def on_download_release(self) -> None:
            def _task() -> None:
                self.enqueue_log("INFO", f"Querying latest release on {GITHUB_REPO}...")
                rel = fetch_latest_release_info()
                tag = rel.get("tag_name", "latest")
                self.enqueue_log("OK", f"Latest release: {tag}")
                dl_dir = self.work_dir / "downloads" / tag
                dl_dir.mkdir(parents=True, exist_ok=True)

                wanted = []
                for asset in rel.get("assets", []):
                    name = asset["name"]
                    low = name.lower()
                    if (
                        ((low.startswith("pipa-ubuntu-") or low.startswith("pipa-fedora-"))
                         and (low.endswith(".zip") or low.endswith(".tar.zst"))
                         and "installer" not in low)
                        or name == "pipa-installer-boot.img"
                        or name == "PipaDualBootSwitcher.apk"
                    ):
                        wanted.append((name, asset["browser_download_url"], asset.get("size", 0)))

                if not wanted:
                    raise RuntimeError(f"No matching Ubuntu release assets found in release '{tag}'.")

                for name, url, sz in wanted:
                    dest = dl_dir / name
                    if dest.is_file() and sz and dest.stat().st_size == sz:
                        self.enqueue_log("OK", f"Already downloaded: {name}")
                        continue
                    self.enqueue_log("INFO", f"Downloading {name} ({sz / (1024**2):.1f} MiB)...")

                    def _cb(done: int, total: int, n=name) -> None:
                        pct = (done / total * 100) if total else 0
                        self.enqueue_progress(pct, f"Downloading {n}: {done / (1024**2):.1f} / {total / (1024**2):.1f} MiB")

                    download_file(url, dest, progress_cb=_cb)
                    self.enqueue_log("OK", f"Downloaded {name}")

                def _apply() -> None:
                    self.local_path_var.set(str(dl_dir))
                    self.release_mode.set("local")
                    self._update_release_mode_ui()
                    self.gh_info_lbl.configure(text=f"Downloaded {tag} -> {dl_dir}", fg=SUCCESS)

                self.enqueue_call(_apply)
                self.enqueue_progress(100, f"Release {tag} ready!")

            self.run_bg("Fetching latest GitHub Release...", _task)

        # --- Step 2: Safety Backup & Probe ---
        def _build_step2_backup(self) -> tk.Frame:
            page = tk.Frame(self.pages_container, bg=BG)

            c1 = self._make_card(
                page,
                "1. Boot Zero-TWRP Installer & Inspect UFS Partition Table (Read-Only)",
                "Boots pipa-installer-boot.img strictly into RAM (zero flash writes), verifies product=pipa, and reads /dev/sda + boot/dtbo slots.",
                right_widget_fn=lambda hdr: ttk.Button(
                    hdr, text="Connect & Probe Tablet", style="Accent.TButton", command=self.on_probe_tablet
                ).pack(side="right"),
            )
            self.probe_summary_lbl = tk.Label(
                c1, text="Waiting for probe... Click 'Connect & Probe Tablet' with USB connected.",
                bg=INPUT_BG, fg=MUTED, font=FONT_MONO, justify="left", anchor="w",
                padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1
            )
            self.probe_summary_lbl.pack(fill="x", pady=(4, 0))

            c2 = self._make_card(
                page,
                "2. Mandatory SHA-256 Verified PC Backup",
                "Streams gpt_sda.bin and your Android slot's dtbo + boot images over USB serial into ./pipa-backups/<timestamp>/ and verifies exact SHA-256 checksums.",
                right_widget_fn=lambda hdr: ttk.Button(
                    hdr, text="Backup to PC Now", style="Accent.TButton", command=self.on_run_backup
                ).pack(side="right"),
            )
            row2 = tk.Frame(c2, bg=CARD_BG)
            row2.pack(fill="x", pady=(2, 6))
            ttk.Checkbutton(
                row2, text="Skip backup (I already saved a verified PC backup from an earlier run)",
                variable=self.skip_backup_var, command=self._update_backup_state
            ).pack(side="left")
            self.backup_status_lbl = tk.Label(
                c2, text="No backup saved in this session yet.",
                bg=INPUT_BG, fg=WARN, font=FONT_SMALL, padx=12, pady=8, anchor="w",
                highlightbackground=BORDER, highlightthickness=1
            )
            self.backup_status_lbl.pack(fill="x", pady=(4, 0))
            return page

        def _update_backup_state(self) -> None:
            self.step_done[1] = bool(self.orch.backup_dir or self.skip_backup_var.get())
            self._refresh_sidebar()

        def on_probe_tablet(self) -> None:
            def _task() -> None:
                port, info = self.orch.connect_or_boot_agent(self.assets.installer_boot_img)
                ud = info.userdata_part
                ud_txt = f"#{ud.number} ({ud.size_gib:.2f} GiB @ LBA {ud.start_512 // max(1, info.sector_bytes // 512)})" if ud else "NOT FOUND"
                lx_txt = f"FOUND ({info.linux_dev})" if info.has_linux else "Not created yet (first-time dual-boot)"
                a_slot, l_slot, s_src = self.orch.resolve_slots(probe=info)
                summary = (
                    f"USB Serial : {port}  |  sgdisk -v: {info.sgdisk_verify}\n"
                    f"UFS Disk   : {info.disk} ({info.disk_gib:.2f} GiB, {info.sector_bytes}B sectors, {len(info.partitions)} partitions)\n"
                    f"Slots      : Android=Slot {a_slot.upper()}  |  Linux=Slot {l_slot.upper()}  (source={s_src}; dtbo_a={info.dtbo_a_state}, dtbo_b={info.dtbo_b_state})\n"
                    f"userdata   : {ud_txt}\n"
                    f"linux      : {lx_txt}"
                )

                def _ui() -> None:
                    self.probe_summary_lbl.configure(text=summary, fg=SUCCESS)
                    self._refresh_storage_step_from_probe()

                self.enqueue_call(_ui)

            self.run_bg("Connecting to Zero-TWRP installer agent...", _task, on_done=lambda: self.refresh_device_status(manual=True))

        def on_run_backup(self) -> None:
            def _task() -> None:
                if not self.orch.agent_port:
                    self.orch.connect_or_boot_agent(self.assets.installer_boot_img)
                bdir = self.orch.run_mandatory_backup()

                def _ui() -> None:
                    self.backup_status_lbl.configure(text=f"✓ SHA-256 verified backup saved: {bdir}", fg=SUCCESS)
                    self._update_backup_state()

                self.enqueue_call(_ui)

            a_slot, _, _ = self.orch.resolve_slots()
            self.run_bg(f"Backing up gpt_sda, dtbo_{a_slot}, and boot_{a_slot}...", _task)

        # --- Step 3: Storage Split (Custom Canvas Slider + Metric Cards) ---
        def _build_step3_storage(self) -> tk.Frame:
            page = tk.Frame(self.pages_container, bg=BG)

            self.existing_linux_banner = tk.Frame(page, bg=SUCCESS_BG, padx=16, pady=10, highlightbackground=SUCCESS, highlightthickness=1)
            tk.Label(
                self.existing_linux_banner,
                text="✓ Existing 'linux' partition detected! Repartitioning is automatically skipped — Android data stays 100% untouched.",
                bg=SUCCESS_BG, fg="#ECFDF5", font=FONT_BOLD, wraplength=740, justify="left"
            ).pack(anchor="w")

            card = self._make_card(
                page,
                "Android vs Ubuntu Storage Allocation",
                "Uses exact 4096-byte UFS LBA arithmetic (1 MiB aligned, guaranteed never to overlap partition 33 rescue).",
            )

            ttk.Checkbutton(
                card, text="Skip Repartitioning (keep existing Android userdata & existing 'linux' partition)",
                variable=self.skip_repart_var, command=self._refresh_storage_visuals
            ).pack(anchor="w", pady=(0, 8))

            # 3 Metric Readout Cards
            metrics = tk.Frame(card, bg=CARD_BG)
            metrics.pack(fill="x", pady=(0, 8))
            for idx in range(3):
                metrics.columnconfigure(idx, weight=1)

            def _metric(col: int, title: str, accent: str) -> tk.Label:
                box = tk.Frame(metrics, bg=INPUT_BG, padx=12, pady=8, highlightbackground=BORDER, highlightthickness=1)
                box.grid(row=0, column=col, sticky="ew", padx=(0 if col == 0 else 5, 5 if col < 2 else 0))
                tk.Frame(box, bg=accent, height=2).pack(fill="x", pady=(0, 5))
                tk.Label(box, text=title, bg=INPUT_BG, fg=MUTED, font=FONT_XS_BOLD).pack(anchor="w")
                val = tk.Label(box, text="--", bg=INPUT_BG, fg=TEXT, font=(UI_FAMILY, 13, "bold"))
                val.pack(anchor="w")
                return val

            self.m_android_lbl = _metric(0, "ANDROID (userdata)", INDIGO)
            self.m_esp_lbl = _metric(1, "EFI / U-BOOT (esp)", WARN)
            self.m_fedora_lbl = _metric(2, "UBUNTU 26.04 (linux)", ACCENT)

            # Proportional Storage Canvas Bar
            self.bar_canvas = tk.Canvas(card, height=34, bg=INPUT_BG, highlightthickness=1, highlightbackground=BORDER)
            self.bar_canvas.pack(fill="x", pady=(2, 8))
            self.bar_canvas.bind("<Configure>", lambda _e: self._refresh_storage_visuals())

            # Custom Smooth Interactive Canvas Slider
            srow = tk.Frame(card, bg=CARD_BG)
            srow.pack(fill="x", pady=(0, 6))
            tk.Label(srow, text="Ubuntu Size:", bg=CARD_BG, fg=TEXT_SEC, font=FONT_BOLD).pack(side="left", padx=(0, 10))
            self.slider_canvas = tk.Canvas(srow, height=28, bg=CARD_BG, highlightthickness=0, cursor="hand2")
            self.slider_canvas.pack(side="left", fill="x", expand=True, padx=(0, 10))
            self.slider_canvas.bind("<Configure>", lambda _e: self._draw_custom_slider())
            self.slider_canvas.bind("<Button-1>", self._on_slider_drag)
            self.slider_canvas.bind("<B1-Motion>", self._on_slider_drag)
            self.slider_val_lbl = tk.Label(srow, text="64 GiB", bg=ACCENT_BG, fg=ACCENT, font=FONT_BOLD, padx=10, pady=3)
            self.slider_val_lbl.pack(side="right")

            preset_row = tk.Frame(card, bg=CARD_BG)
            preset_row.pack(fill="x", pady=(2, 8))
            for val in (48, 64, 96, 128):
                ttk.Button(
                    preset_row, text=f"{val} GiB", style="Secondary.TButton",
                    command=lambda v=val: self._set_fedora_preset(v)
                ).pack(side="left", padx=(0, 6))
            ttk.Checkbutton(
                preset_row, text="Include 128 MiB FAT32 ESP (U-Boot)",
                variable=self.include_esp_var, command=self._refresh_storage_visuals
            ).pack(side="right")

            self.plan_details_lbl = tk.Label(
                card, text="Probe tablet in Step 2 to inspect exact hardware LBAs.",
                bg=INPUT_BG, fg=MUTED, font=FONT_MONO, justify="left", anchor="w",
                padx=10, pady=6, highlightbackground=BORDER, highlightthickness=1
            )
            self.plan_details_lbl.pack(fill="x")

            # Confirmation box for destructive first-time repartition
            wcard = tk.Frame(page, bg=DANGER_BG, padx=16, pady=10, highlightbackground=DANGER, highlightthickness=1)
            wcard.pack(fill="x")
            tk.Label(
                wcard,
                text="⚠ FIRST-TIME REPARTITION WIPES ANDROID USERDATA ONCE — Back up personal files first!",
                bg=DANGER_BG, fg="#FECACA", font=FONT_BOLD
            ).pack(anchor="w")
            crow = tk.Frame(wcard, bg=DANGER_BG)
            crow.pack(fill="x", pady=(6, 0))
            tk.Label(crow, text="Type REPARTITION to confirm:", bg=DANGER_BG, fg=TEXT_SEC, font=FONT_SMALL).pack(side="left")
            self._styled_entry(crow, self.confirm_repart_var, width=18).pack(side="left", padx=10, ipady=4)
            ttk.Button(crow, text="Execute Repartition Now", style="Danger.TButton", command=self.on_execute_repartition).pack(side="left")
            return page

        def _draw_custom_slider(self) -> None:
            c = self.slider_canvas
            c.delete("all")
            w = max(120, c.winfo_width())
            h = 28
            pad = 12
            lo, hi = MIN_FEDORA_GIB, max(MIN_FEDORA_GIB + 1, self.fedora_max_gib)
            val = max(lo, min(hi, self.fedora_gib_var.get()))
            frac = (val - lo) / (hi - lo)
            tx = int(pad + frac * (w - 2 * pad))
            cy = h // 2
            c.create_line(pad, cy, w - pad, cy, fill=INPUT_BG, width=6, capstyle="round")
            c.create_line(pad, cy, tx, cy, fill=ACCENT, width=6, capstyle="round")
            c.create_oval(tx - 9, cy - 9, tx + 9, cy + 9, fill=TEXT, outline=ACCENT, width=2)
            self.slider_val_lbl.configure(text=f"{val} GiB")

        def _on_slider_drag(self, event) -> None:
            if self.skip_repart_var.get():
                return
            w = max(120, self.slider_canvas.winfo_width())
            pad = 12
            frac = max(0.0, min(1.0, (event.x - pad) / max(1, w - 2 * pad)))
            lo, hi = MIN_FEDORA_GIB, max(MIN_FEDORA_GIB + 1, self.fedora_max_gib)
            new_val = int(round(lo + frac * (hi - lo)))
            if new_val != self.fedora_gib_var.get():
                self.fedora_gib_var.set(new_val)
                self._refresh_storage_visuals()

        def _set_fedora_preset(self, gib: int) -> None:
            self.skip_repart_var.set(False)
            self.fedora_gib_var.set(min(gib, self.fedora_max_gib))
            self._refresh_storage_visuals()

        def _refresh_storage_step_from_probe(self) -> None:
            info = self.orch.probe_info
            if not info:
                return
            if info.has_linux:
                self.existing_linux_banner.pack(fill="x", pady=(0, 10), before=self.pages[2].winfo_children()[1])
                self.skip_repart_var.set(True)
                self.step_done[2] = True
            else:
                self.existing_linux_banner.pack_forget()
                self.fedora_max_gib = max_fedora_gib_for_probe(info, self.include_esp_var.get())
                if self.fedora_gib_var.get() > self.fedora_max_gib:
                    self.fedora_gib_var.set(max(MIN_FEDORA_GIB, self.fedora_max_gib // 2))
            self._refresh_storage_visuals()

        def _refresh_storage_visuals(self) -> None:
            self._draw_custom_slider()
            c = self.bar_canvas
            c.delete("all")
            w = max(300, c.winfo_width())
            h = 34

            info = self.orch.probe_info
            if self.skip_repart_var.get():
                c.create_rectangle(0, 0, w, h, fill=SUCCESS_BG, outline="")
                c.create_text(w // 2, h // 2, text="Repartition Skipped — Existing Partitions Kept Intact", fill="#ECFDF5", font=FONT_BOLD)
                self.m_android_lbl.configure(text="Untouched")
                self.m_esp_lbl.configure(text="Untouched")
                self.m_fedora_lbl.configure(text="Existing linux")
                self.plan_details_lbl.configure(text="Safe mode: Android userdata will NOT be modified.", fg=SUCCESS)
                self.step_done[2] = True
                self._refresh_sidebar()
                return

            if not info:
                total_g = 216.0
                fed_g = float(self.fedora_gib_var.get())
                esp_m = ESP_MIB if self.include_esp_var.get() else 0
                and_g = max(24.0, total_g - fed_g - (esp_m / 1024.0))
                self.m_android_lbl.configure(text=f"~{and_g:.1f} GiB")
                self.m_esp_lbl.configure(text=f"{esp_m} MiB" if esp_m else "Disabled")
                self.m_fedora_lbl.configure(text=f"{fed_g:.1f} GiB")
                self._draw_bar_segments(c, w, h, and_g, esp_m / 1024.0, fed_g)
                self.plan_details_lbl.configure(text="Preview (probe tablet in Step 2 for exact hardware LBA layout).", fg=MUTED)
                return

            if info.has_linux:
                self.plan_details_lbl.configure(text="linux partition already exists. Check 'Skip Repartitioning' above.", fg=SUCCESS)
                return

            try:
                plan = compute_repartition_plan(info, self.fedora_gib_var.get(), self.include_esp_var.get())
                self.m_android_lbl.configure(text=f"{plan.android_gib:.2f} GiB")
                self.m_esp_lbl.configure(text=f"{plan.esp_mib} MiB" if plan.include_esp else "Disabled")
                self.m_fedora_lbl.configure(text=f"{plan.fedora_gib:.2f} GiB")
                self._draw_bar_segments(c, w, h, plan.android_gib, plan.esp_mib / 1024.0, plan.fedora_gib)
                esp_line = f"  esp      #{plan.esp_num}: LBA {plan.esp_start_lba}..{plan.esp_end_lba} ({plan.esp_mib} MiB FAT32)\n" if plan.include_esp else ""
                self.plan_details_lbl.configure(
                    text=(
                        f"  userdata #{plan.userdata_num}: LBA {plan.userdata_start_lba}..{plan.userdata_end_lba} ({plan.android_gib:.2f} GiB)\n"
                        f"{esp_line}"
                        f"  linux    #{plan.linux_num}: LBA {plan.linux_start_lba}..{plan.linux_end_lba} ({plan.fedora_gib:.2f} GiB)"
                    ),
                    fg=TEXT_SEC,
                )
            except Exception as e:
                self.plan_details_lbl.configure(text=f"⚠ {e}", fg=WARN)

        def _draw_bar_segments(self, c: tk.Canvas, w: int, h: int, and_g: float, esp_g: float, fed_g: float) -> None:
            tot = max(1.0, and_g + esp_g + fed_g)
            w_and = int(w * (and_g / tot))
            w_esp = max(6, int(w * (esp_g / tot))) if esp_g > 0 else 0
            c.create_rectangle(0, 0, w_and, h, fill=INDIGO, outline="")
            c.create_text(w_and // 2, h // 2, text=f"Android · {and_g:.1f} GiB", fill=TEXT, font=FONT_BOLD)
            x = w_and
            if w_esp:
                c.create_rectangle(x, 0, x + w_esp, h, fill=WARN, outline="")
                x += w_esp
            c.create_rectangle(x, 0, w, h, fill=ACCENT, outline="")
            c.create_text(x + (w - x) // 2, h // 2, text=f"Ubuntu · {fed_g:.1f} GiB", fill="#04111D", font=FONT_BOLD)

        def on_execute_repartition(self) -> None:
            if self.skip_repart_var.get():
                messagebox.showinfo(APP_TITLE, "Skip Repartitioning is checked. Proceed to Step 4.")
                return
            if not self.orch.backup_dir and not self.skip_backup_var.get():
                messagebox.showwarning(APP_TITLE, "Please complete the Mandatory Backup in Step 2 first!")
                return
            if self.confirm_repart_var.get().strip() != "REPARTITION":
                messagebox.showwarning(APP_TITLE, "Type REPARTITION in uppercase to confirm wiping userdata.")
                return
            if not self.orch.probe_info or not self.orch.agent_port:
                messagebox.showwarning(APP_TITLE, "Probe the tablet in Step 2 first.")
                return

            plan = compute_repartition_plan(self.orch.probe_info, self.fedora_gib_var.get(), self.include_esp_var.get())

            def _task() -> None:
                assert self.orch.agent_port
                with PipaAgentClient(self.orch.agent_port, self.enqueue_log) as cli:
                    res = cli.repartition(plan.requested_fedora_gib, plan.include_esp, "PIPA_WIPE_USERDATA")
                    self.enqueue_log("OK", f"Tablet repartition succeeded: {res}")
                    self.orch.probe_info = cli.probe()
                self.enqueue_progress(100, "Repartition complete! Boot Android once to format smaller userdata.")
                self.enqueue_call(lambda: (
                    setattr(self, "step_done", [self.step_done[0], self.step_done[1], True, self.step_done[3], self.step_done[4]]),
                    self._refresh_sidebar(),
                    messagebox.showinfo(
                        APP_TITLE,
                        "Repartition complete!\n\nNext: Click 'Restore Android' once so Android formats the smaller userdata cleanly, then continue to Step 4 & 5."
                    ),
                ))

            self.run_bg("Repartitioning /dev/sda with sgdisk...", _task)

        # --- Step 4: Ubuntu Account & Wi-Fi ---
        def _build_step4_account(self) -> tk.Frame:
            page = tk.Frame(self.pages_container, bg=BG)

            card = self._make_card(
                page,
                "First-Boot Provisioning (/etc/pipa-firstboot.env)",
                "Applied automatically on Ubuntu's first boot (user rename, passwords, hostname, timezone, GNOME auto-login, Wi-Fi, resize2fs), then deleted.",
            )

            grid = tk.Frame(card, bg=CARD_BG)
            grid.pack(fill="x", pady=(4, 0))
            grid.columnconfigure(1, weight=1)
            grid.columnconfigure(3, weight=1)

            def _field(r: int, c: int, label: str, var: tk.StringVar, secret: bool = False) -> tk.Entry:
                tk.Label(grid, text=label, bg=CARD_BG, fg=TEXT_SEC, font=FONT_SMALL).grid(row=r, column=c, sticky="w", padx=(0, 8), pady=7)
                ent = self._styled_entry(grid, var, show="•" if secret else "")
                ent.grid(row=r, column=c + 1, sticky="ew", padx=(0, 16), pady=7, ipady=6)
                return ent

            _field(0, 0, "Linux Username", self.user_var)
            _field(0, 2, "Hostname", self.host_var)
            self.e_pass = _field(1, 0, "User Password", self.pass_var, secret=True)
            self.e_rpass = _field(1, 2, "Root Password", self.root_pass_var, secret=True)

            tz_lbl_row = tk.Frame(grid, bg=CARD_BG)
            tz_lbl_row.grid(row=2, column=0, sticky="w", padx=(0, 8), pady=7)
            tk.Label(tz_lbl_row, text="Timezone", bg=CARD_BG, fg=TEXT_SEC, font=FONT_SMALL).pack(side="left")
            if self.detected_tz and self.detected_tz != "UTC":
                self._pill(tz_lbl_row, "AUTO", SUCCESS, SUCCESS_BG).pack(side="left", padx=(6, 0))
            tz_list = [self.detected_tz] + [z for z in COMMON_TIMEZONES if z != self.detected_tz]
            ttk.Combobox(grid, textvariable=self.tz_var, values=tz_list).grid(row=2, column=1, sticky="ew", padx=(0, 16), pady=7)

            ttk.Checkbutton(grid, text="Enable GNOME Auto-Login", variable=self.autologin_var).grid(row=2, column=2, columnspan=2, sticky="w", pady=7)

            _field(3, 0, "Wi-Fi SSID (optional)", self.wifi_ssid_var)
            self.e_wpass = _field(3, 2, "Wi-Fi Password", self.wifi_pass_var, secret=True)

            ttk.Checkbutton(
                card, text="Show passwords", variable=self.show_pass_var, command=self._toggle_passwords
            ).pack(anchor="w", pady=(8, 0))
            return page

        def _toggle_passwords(self) -> None:
            ch = "" if self.show_pass_var.get() else "•"
            for e in (self.e_pass, self.e_rpass, self.e_wpass):
                e.configure(show=ch)

        # --- Step 5: Flash & Boot ---
        def _build_step5_flash(self) -> tk.Frame:
            page = tk.Frame(self.pages_container, bg=BG)

            card = self._make_card(
                page,
                "Pre-Flight Summary & Ubuntu Slot Flash",
                "Extracts boot.img + root.img, flashes the opposite Linux slot (boot_<slot>, linux, erases dtbo_<slot>), writes /etc/pipa-firstboot.env, and boots Ubuntu 26.04.",
            )
            self.flash_summary_lbl = tk.Label(
                card, text="", bg=INPUT_BG, fg=TEXT_SEC, font=FONT_MONO, justify="left",
                anchor="w", padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1
            )
            self.flash_summary_lbl.pack(fill="x", pady=(2, 12))

            btn_row = tk.Frame(card, bg=CARD_BG)
            btn_row.pack(fill="x")
            ttk.Button(btn_row, text="Dry-Run Preview (Zero Writes)", style="Secondary.TButton", command=lambda: self.on_flash(dry_run=True)).pack(side="left", padx=(0, 10))
            ttk.Button(btn_row, text="Flash & Boot Ubuntu 26.04", style="Accent.TButton", command=lambda: self.on_flash(dry_run=False)).pack(side="left")

            apk_card = self._make_card(
                page,
                "Install Pipa DualBoot Switcher APK on Android",
                "Boot Android with USB Debugging enabled to install PipaDualBootSwitcher.apk for 1-tap switching between Android & Ubuntu.",
                right_widget_fn=lambda hdr: ttk.Button(
                    hdr, text="Install APK via ADB", style="Secondary.TButton", command=self.on_install_apk
                ).pack(side="right"),
            )
            tk.Label(
                apk_card, text="Note: Rebooting between OSes does not affect your apps — your Android slot remains Android and the opposite slot boots Ubuntu.",
                bg=CARD_BG, fg=MUTED, font=FONT_SMALL
            ).pack(anchor="w")
            return page

        def _refresh_flash_summary(self) -> None:
            src = self.assets.fedora_archive or self.assets.root_img or "NOT SELECTED (choose in Step 1)"
            inst = self.assets.installer_boot_img.name if self.assets.installer_boot_img else "Not loaded (default login: user / 147147)"
            android_slot, linux_slot, slot_source = self.orch.resolve_slots()
            txt = (
                f"  Ubuntu Image : {src}\n"
                f"  Installer    : {inst}\n"
                f"  Account      : {self.user_var.get()}@{self.host_var.get()}  |  TZ: {self.tz_var.get()}  |  AutoLogin: {'Yes' if self.autologin_var.get() else 'No'}\n"
                f"  Wi-Fi        : {self.wifi_ssid_var.get() or '(configure after boot)'}\n"
                f"  Target Slot  : Slot {linux_slot.upper()} (boot_{linux_slot} + linux + erase dtbo_{linux_slot}) — Android Slot {android_slot.upper()} stays untouched ({slot_source})"
            )
            self.flash_summary_lbl.configure(text=txt)

        def on_flash(self, dry_run: bool) -> None:
            cfg = FirstBootConfig(
                username=self.user_var.get().strip(),
                password=self.pass_var.get(),
                root_password=self.root_pass_var.get(),
                hostname=self.host_var.get().strip(),
                timezone=self.tz_var.get().strip() or "UTC",
                autologin=self.autologin_var.get(),
                wifi_ssid=self.wifi_ssid_var.get().strip(),
                wifi_pass=self.wifi_pass_var.get(),
            )
            try:
                build_firstboot_env(cfg)
            except Exception as e:
                messagebox.showerror(APP_TITLE, str(e))
                return

            android_slot, linux_slot, _ = self.orch.resolve_slots()
            if not dry_run:
                if not (self.assets.fedora_archive or (self.assets.boot_img and self.assets.root_img)):
                    messagebox.showerror(APP_TITLE, "Select or download the Ubuntu 26.04 release in Step 1 first.")
                    return
                if not messagebox.askyesno(
                    APP_TITLE,
                    f"Flash Ubuntu 26.04 to Slot {linux_slot.upper()} (boot_{linux_slot} + linux + erase dtbo_{linux_slot}) and reboot into Ubuntu?\n\nYour Android Slot {android_slot.upper()} (boot_{android_slot} + dtbo_{android_slot}) will NOT be modified."
                ):
                    return

            def _task() -> None:
                self.orch.flash_and_provision(self.assets, cfg, dry_run=dry_run)
                if not dry_run:
                    self.step_done[4] = True
                    self.enqueue_call(self._refresh_sidebar)

            self.run_bg("Running dry-run preview..." if dry_run else f"Flashing Ubuntu 26.04 to Slot {linux_slot.upper()}...", _task)

        def on_install_apk(self) -> None:
            if not self.assets.dualboot_apk or not self.assets.dualboot_apk.is_file():
                f = filedialog.askopenfilename(title="Select PipaDualBootSwitcher.apk", filetypes=[("APK", "*.apk")])
                if not f:
                    return
                self.assets.dualboot_apk = Path(f)

            def _task() -> None:
                self.orch.tools.ensure_platform_tools()
                if not self.orch.tools.adb_devices():
                    raise RuntimeError("No Android device detected via ADB. Boot Android with USB Debugging enabled.")
                assert self.assets.dualboot_apk
                self.orch.tools.adb_install_apk(self.assets.dualboot_apk)
                self.enqueue_progress(100, "PipaDualBootSwitcher.apk installed!")

            self.run_bg("Installing PipaDualBootSwitcher.apk...", _task)

        def on_restore_android(self) -> None:
            if not messagebox.askyesno(APP_TITLE, "Switch active slot back to Android (HyperOS) and reboot?"):
                return
            self.run_bg(
                "Checking / switching back to Android...",
                self.orch.restore_android,
                on_done=lambda: self.refresh_device_status(manual=True),
            )

        # --- Navigation & Continuous Live Device Detection ---
        def show_step(self, idx: int) -> None:
            self.current_step = max(0, min(len(self.pages) - 1, idx))
            for i, p in enumerate(self.pages):
                if i == self.current_step:
                    p.pack(fill="both", expand=True)
                else:
                    p.pack_forget()
            title, sub = self.STEP_META[self.current_step]
            self.hdr_step_title.configure(text=f"Step {self.current_step + 1} · {title}")
            self.hdr_step_sub.configure(text=sub)

            if self.current_step == 2:
                self._refresh_storage_visuals()
            elif self.current_step == 4:
                self._refresh_flash_summary()
            self.page_canvas.update_idletasks()
            self.page_canvas.configure(scrollregion=self.page_canvas.bbox("all"))
            self.page_canvas.yview_moveto(0.0)
            self.btn_back.configure(state="disabled" if self.current_step == 0 else "normal")
            self.btn_next.configure(text="Close" if self.current_step == len(self.pages) - 1 else "Next  →")
            self._refresh_sidebar()

        def _refresh_sidebar(self) -> None:
            for i, sc in enumerate(self.step_cards):
                active = i == self.current_step
                done = self.step_done[i]
                row_bg = CARD_ALT if active else SIDEBAR_BG
                bar_col = ACCENT if active else (SUCCESS if done else SIDEBAR_BG)
                b_bg = ACCENT_BG if active else (SUCCESS_BG if done else CARD_ALT)
                b_fg = ACCENT if active else (SUCCESS if done else TEXT_SEC)
                t_fg = TEXT if active else (SUCCESS if done else TEXT_SEC)

                for k in ("row", "inner", "txt_box"):
                    sc[k].configure(bg=row_bg)
                sc["bar"].configure(bg=bar_col)
                sc["badge"].configure(text="✓" if done else f"{i + 1}", bg=b_bg, fg=b_fg)
                sc["title"].configure(bg=row_bg, fg=t_fg)
                sc["desc"].configure(bg=row_bg)

        def prev_step(self) -> None:
            self.show_step(self.current_step - 1)

        def next_step(self) -> None:
            if self.current_step == len(self.pages) - 1:
                root.destroy()
            else:
                self.show_step(self.current_step + 1)

        def _start_auto_device_monitor(self) -> None:
            self.refresh_device_status(manual=False)
            root.after(2200, self._start_auto_device_monitor)

        def _apply_snapshot_to_ui(self, snap: DeviceSnapshot, adb_path: Optional[str], fb_path: Optional[str], manual: bool) -> None:
            # Debounce brief transient USB/ADB server hiccups during polling
            if snap.mode == "none" and not manual and self._last_mode not in (None, "none"):
                self._none_streak += 1
                if self._none_streak < 2:
                    return
            else:
                self._none_streak = 0

            mode_colors = {
                "adb": (SUCCESS, SUCCESS_BG),
                "fastboot": (ACCENT, ACCENT_BG),
                "installer": (ACCENT, ACCENT_BG),
                "adb_unauth": (WARN, WARN_BG),
                "adb_offline": (WARN, WARN_BG),
                "driver_issue": (WARN, WARN_BG),
                "wrong_device": (DANGER, DANGER_BG),
                "none": (MUTED, CARD_ALT),
            }
            fg, _bg = mode_colors.get(snap.mode, (MUTED, CARD_ALT))

            # Sidebar summary
            self.sb_headline.configure(text=snap.headline, fg=fg)
            self.sb_detail.configure(text=snap.detail)

            # Top header chips
            if snap.adb_state == "device":
                self.chip_adb.configure(text=f" ADB: {snap.adb_serial} ", fg=SUCCESS, bg=SUCCESS_BG)
            elif snap.adb_state == "unauthorized":
                self.chip_adb.configure(text=" ADB: UNAUTH ", fg=WARN, bg=WARN_BG)
            else:
                self.chip_adb.configure(text=" ADB: OFF ", fg=MUTED, bg=CARD_ALT)

            if snap.fastboot_serial:
                slot = f" ({snap.fastboot_slot.upper()})" if snap.fastboot_slot else ""
                self.chip_fb.configure(text=f" FASTBOOT: {snap.fastboot_product or 'pipa'}{slot} ", fg=ACCENT, bg=ACCENT_BG)
            else:
                self.chip_fb.configure(text=" FASTBOOT: OFF ", fg=MUTED, bg=CARD_ALT)

            if snap.serial_port:
                self.chip_ser.configure(text=f" INSTALLER: {snap.serial_port} ", fg=ACCENT, bg=ACCENT_BG)
            else:
                self.chip_ser.configure(text=" INSTALLER: OFF ", fg=MUTED, bg=CARD_ALT)

            # Step 1 Diagnostics tiles
            if snap.adb_state == "device":
                self.d1_adb_pill.configure(text=" READY ", fg=SUCCESS, bg=SUCCESS_BG)
                self.d1_adb_val.configure(text=f"{snap.adb_serial} · {snap.adb_model or snap.adb_product or 'pipa'}", fg=TEXT)
            elif snap.adb_state == "unauthorized":
                self.d1_adb_pill.configure(text=" UNAUTHORIZED ", fg=WARN, bg=WARN_BG)
                self.d1_adb_val.configure(text=f"{snap.adb_serial} — tap Allow USB Debugging on tablet", fg=WARN)
            elif snap.adb_state != "none":
                self.d1_adb_pill.configure(text=f" {snap.adb_state.upper()} ", fg=WARN, bg=WARN_BG)
                self.d1_adb_val.configure(text=f"{snap.adb_serial}", fg=WARN)
            else:
                self.d1_adb_pill.configure(text=" OFFLINE ", fg=MUTED, bg=CARD_ALT)
                self.d1_adb_val.configure(text="Not connected in Android", fg=MUTED)

            if snap.fastboot_serial:
                ok_fb = (snap.fastboot_product or "pipa").lower() == "pipa"
                self.d1_fb_pill.configure(
                    text=" READY " if ok_fb else " WRONG DEVICE ",
                    fg=ACCENT if ok_fb else DANGER,
                    bg=ACCENT_BG if ok_fb else DANGER_BG,
                )
                slot_s = f"Slot {snap.fastboot_slot.upper()}" if snap.fastboot_slot else "Fastboot"
                self.d1_fb_val.configure(
                    text=f"{snap.fastboot_serial} · {snap.fastboot_product or 'pipa'} · {slot_s}",
                    fg=TEXT if ok_fb else DANGER,
                )
            elif snap.driver_warning:
                self.d1_fb_pill.configure(text=" NO DRIVER ", fg=WARN, bg=WARN_BG)
                self.d1_fb_val.configure(text=snap.driver_warning, fg=WARN)
            else:
                self.d1_fb_pill.configure(text=" OFFLINE ", fg=MUTED, bg=CARD_ALT)
                self.d1_fb_val.configure(text="Not in bootloader mode", fg=MUTED)

            if snap.serial_port:
                self.d1_ser_pill.configure(text=" ACTIVE ", fg=ACCENT, bg=ACCENT_BG)
                self.d1_ser_val.configure(text=f"{snap.serial_port} (USB Gadget VID_0525)", fg=TEXT)
            else:
                self.d1_ser_pill.configure(text=" STANDBY ", fg=MUTED, bg=CARD_ALT)
                self.d1_ser_val.configure(text="Boots automatically when Probing / Flashing", fg=MUTED)

            if adb_path and fb_path:
                self.d1_tools_pill.configure(text=" INSTALLED ", fg=SUCCESS, bg=SUCCESS_BG)
                self.d1_tools_val.configure(text=str(Path(fb_path).parent), fg=TEXT_SEC)
            else:
                self.d1_tools_pill.configure(text=" MISSING ", fg=WARN, bg=WARN_BG)
                self.d1_tools_val.configure(text="Click 'Install Platform Tools' above", fg=WARN)

            self.d1_hint_bar.configure(
                text=f"Status: {snap.hint}",
                fg=fg if snap.mode != "none" else TEXT_SEC,
            )

            # Log only on actual connection state transitions or manual scan
            if manual or (self._last_mode is not None and snap.mode != self._last_mode):
                lvl = "OK" if snap.mode in ("adb", "fastboot", "installer") else ("ERR" if snap.mode == "wrong_device" else "INFO")
                self._append_log(lvl, f"USB Detection: {snap.headline} ({snap.detail})")
            self._last_mode = snap.mode

        def refresh_device_status(self, manual: bool = False) -> None:
            if self._poll_inflight or self.busy:
                return
            self._poll_inflight = True

            def _scan() -> None:
                try:
                    snap = self.orch.tools.detect_snapshot(fb_cache=self._fb_cache)
                    adb_p, fb_p = self.orch.tools.adb, self.orch.tools.fastboot
                    self.enqueue_call(lambda s=snap, a=adb_p, f=fb_p, m=manual: self._apply_snapshot_to_ui(s, a, f, m))
                finally:
                    self._poll_inflight = False

            threading.Thread(target=_scan, daemon=True).start()

    WizardApp()
    root.mainloop()
    return 0


# ============================================================================
# CLI Entry Point (Headless / Automation / Safe Hardware Testing)
# ============================================================================

def console_log(level: str, msg: str) -> None:
    ts = datetime.datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] [{level}] {msg}", flush=True)


def run_cli(args: argparse.Namespace) -> int:
    script_dir = Path(__file__).resolve().parent
    work_dir = Path.cwd()
    orch = DualBootOrchestrator(
        work_dir=work_dir,
        log=console_log,
        progress=lambda pct, msg: print(f"  [{pct:5.1f}%] {msg}", flush=True),
    )
    if getattr(args, "android_slot", "auto") != "auto":
        orch.override_android_slot = args.android_slot

    local_path = Path(args.local_path) if args.local_path else None
    assets = discover_local_assets(local_path, script_dir=script_dir)
    if args.installer_boot:
        assets.installer_boot_img = Path(args.installer_boot)

    if args.restore_android:
        orch.restore_android()
        return 0

    if args.probe_only or args.backup_only:
        port, info = orch.connect_or_boot_agent(assets.installer_boot_img, preferred_port=args.port)
        a_slot, l_slot, s_src = orch.resolve_slots(probe=info)
        print("\n=== PIPA TABLET PROBE REPORT ===")
        print(f"Port         : {port}")
        print(f"Disk         : {info.disk} ({info.disk_gib:.2f} GiB, {info.sector_bytes}B sectors)")
        print(f"GPT Verify   : {info.sgdisk_verify}")
        print(f"boot_a       : {info.boot_a_dev}")
        print(f"dtbo_a       : {info.dtbo_a_dev} (state={info.dtbo_a_state})")
        print(f"boot_b       : {info.boot_b_dev}")
        print(f"dtbo_b       : {info.dtbo_b_dev} (state={info.dtbo_b_state})")
        print(f"Slots        : Android=Slot {a_slot.upper()}, Linux=Slot {l_slot.upper()} (source={s_src})")
        print(f"userdata     : {info.userdata_dev}")
        print(f"linux        : {info.linux_dev or '(not created yet)'}")
        print(f"Partitions   : {len(info.partitions)} total on /dev/sda")
        ud = info.userdata_part
        if ud:
            print(f"  -> #{ud.number} {ud.name}: start_512={ud.start_512}, size={ud.size_gib:.2f} GiB")

        if args.dry_run and not info.has_linux:
            plan = compute_repartition_plan(info, args.fedora_gb, include_esp=not args.no_esp)
            print("\n=== DRY-RUN REPARTITION PLAN (NO WRITES MADE) ===")
            print(f"  userdata #{plan.userdata_num}: LBA {plan.userdata_start_lba}..{plan.userdata_end_lba} ({plan.android_gib:.2f} GiB)")
            if plan.include_esp:
                print(f"  esp      #{plan.esp_num}: LBA {plan.esp_start_lba}..{plan.esp_end_lba} ({plan.esp_mib} MiB FAT32)")
            print(f"  linux    #{plan.linux_num}: LBA {plan.linux_start_lba}..{plan.linux_end_lba} ({plan.fedora_gib:.2f} GiB)")

        if args.backup_only:
            out_dir = Path(args.backup_dir) if args.backup_dir else None
            bdir = orch.run_mandatory_backup(out_dir=out_dir)
            print(f"\n[OK] Verified backups saved to: {bdir}")
        return 0

    if args.dry_run:
        cfg = FirstBootConfig(
            username=args.username,
            password=args.password,
            root_password=args.root_password,
            hostname=args.hostname,
            timezone=args.timezone,
            autologin=args.autologin,
            wifi_ssid=args.wifi_ssid,
            wifi_pass=args.wifi_pass,
        )
        orch.flash_and_provision(assets, cfg, dry_run=True)
        return 0

    # Interactive CLI wizard fallback
    print(f"=== {APP_TITLE} v{APP_VERSION} (CLI Mode) ===")
    if not local_path:
        ans = input("Already downloaded the release? Enter folder or .zip path (or press Enter to auto-download): ").strip()
        if ans:
            assets = discover_local_assets(Path(ans.strip('"')), script_dir=script_dir)
    if not (assets.fedora_archive or (assets.boot_img and assets.root_img)):
        rel = fetch_latest_release_info()
        tag = rel.get("tag_name", "latest")
        dl_dir = work_dir / "downloads" / tag
        dl_dir.mkdir(parents=True, exist_ok=True)
        for asset in rel.get("assets", []):
            name = asset["name"]
            low = name.lower()
            if (
                ((low.startswith("pipa-ubuntu-") or low.startswith("pipa-fedora-"))
                 and (low.endswith(".zip") or low.endswith(".tar.zst"))
                 and "installer" not in low)
                or name in ("pipa-installer-boot.img", "PipaDualBootSwitcher.apk")
            ):
                console_log("INFO", f"Downloading {name}...")
                download_file(asset["browser_download_url"], dl_dir / name)
        assets = discover_local_assets(dl_dir, script_dir=script_dir)

    port, info = orch.connect_or_boot_agent(assets.installer_boot_img, preferred_port=args.port)
    orch.run_mandatory_backup()

    if not info.has_linux and not args.skip_repartition:
        plan = compute_repartition_plan(info, args.fedora_gb, include_esp=not args.no_esp)
        print(f"\nPlan: Android {plan.android_gib:.1f} GiB | ESP {plan.esp_mib} MiB | Ubuntu {plan.fedora_gib:.1f} GiB")
        tok = input("Type REPARTITION to wipe userdata once and create Ubuntu partition: ").strip()
        if tok != "REPARTITION":
            print("Aborted safely — nothing was modified.")
            return 1
        with PipaAgentClient(port, console_log) as cli:
            cli.repartition(plan.requested_fedora_gib, plan.include_esp, "PIPA_WIPE_USERDATA")
            cli.reboot("bootloader")
        input("Boot Android once to format smaller userdata, then re-enter Fastboot and press Enter...")

    cfg = FirstBootConfig(
        username=args.username,
        password=args.password,
        root_password=args.root_password,
        hostname=args.hostname,
        timezone=args.timezone,
        autologin=args.autologin,
        wifi_ssid=args.wifi_ssid,
        wifi_pass=args.wifi_pass,
    )
    orch.flash_and_provision(assets, cfg, dry_run=False)
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=f"{APP_TITLE} — {APP_SUBTITLE}")
    p.add_argument("--cli", action="store_true", help="Run in terminal CLI mode instead of desktop GUI")
    p.add_argument("--local-path", "--zip", dest="local_path", help="Path to already-downloaded release .zip or folder")
    p.add_argument("--installer-boot", help="Path to pipa-installer-boot.img")
    p.add_argument("--port", help="Explicit USB serial port (e.g. COM5 or /dev/ttyACM0)")
    p.add_argument("--probe-only", action="store_true", help="Read-only hardware probe (zero flash/disk writes)")
    p.add_argument("--backup-only", action="store_true", help="Read-only SHA-256 verified backup of gpt_sda and Android slot dtbo/boot")
    p.add_argument("--backup-dir", help="Destination folder for --backup-only")
    p.add_argument("--dry-run", action="store_true", help="Preview plan without writing to tablet")
    p.add_argument("--restore-android", action="store_true", help="Switch active slot back to Android and reboot")
    p.add_argument("--android-slot", choices=["auto", "a", "b"], default="auto", help="Android slot override ('a', 'b', or 'auto')")
    p.add_argument("--skip-repartition", action="store_true", help="Skip repartitioning (for updating existing Ubuntu)")
    p.add_argument("--ubuntu-gb", "--fedora-gb", dest="fedora_gb", type=int, default=64, help="Ubuntu partition size in GiB (default: 64)")
    p.add_argument("--no-esp", action="store_true", help="Do not create optional 128 MiB FAT32 ESP partition")
    p.add_argument("--username", default="user", help="Ubuntu login username")
    p.add_argument("--password", default="147147", help="Ubuntu login password")
    p.add_argument("--root-password", default="ubuntu", help="Ubuntu root password")
    p.add_argument("--hostname", default="pipa-ubuntu", help="Ubuntu hostname")
    p.add_argument("--timezone", default=detect_pc_iana_timezone(), help="Ubuntu IANA timezone (default: PC timezone)")
    p.add_argument("--autologin", action="store_true", help="Enable GNOME automatic login")
    p.add_argument("--wifi-ssid", default="", help="Optional Wi-Fi SSID for first boot")
    p.add_argument("--wifi-pass", default="", help="Optional Wi-Fi password")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.cli or args.probe_only or args.backup_only or args.dry_run or args.restore_android:
        return run_cli(args)
    rc = launch_gui(
        initial_local_path=Path(args.local_path) if args.local_path else None,
        initial_installer_boot=Path(args.installer_boot) if args.installer_boot else None,
    )
    if rc != 0:
        return run_cli(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
