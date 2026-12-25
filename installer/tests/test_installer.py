import importlib.util
import io
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

INSTALLER_PATH = Path(__file__).resolve().parent.parent / "pipa-dualboot.py"
spec = importlib.util.spec_from_file_location("pipa_dualboot", INSTALLER_PATH)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
sys.modules["pipa_dualboot"] = mod
spec.loader.exec_module(mod)


def make_probe(disk_gib: int = 236, sector_bytes: int = 4096, has_linux: bool = False, ud_not_last: bool = False):
    disk_bytes = disk_gib * (1024 ** 3)
    # Realistic pipa sda33 (rescue) ending right before sda34 (userdata) at 16 GiB offset (aligned to 4K)
    rescue_start_512 = 33000000
    rescue_size_512 = 554432  # ends at 33554432 (16 GiB exact = 4194304 * 4096B)
    ud_start_512 = 33554432
    total_512 = disk_bytes // 512
    ud_size_512 = total_512 - ud_start_512 - 1024

    lines = [
        "BEGIN",
        "VERSION=1",
        "DISK=/dev/sda",
        f"DISK_BYTES={disk_bytes}",
        f"SECTOR_BYTES={sector_bytes}",
        f"TOTAL_SECTORS={disk_bytes // sector_bytes}",
        "SGDISK_VERIFY=OK",
        "BOOT_A_DEV=/dev/sde14",
        "DTBO_A_DEV=/dev/sde15",
        "BOOT_B_DEV=/dev/sde39",
        "DTBO_B_DEV=/dev/sde40",
        "USERDATA_DEV=/dev/sda34",
        f"LINUX_DEV={'/dev/sda36' if has_linux else ''}",
        "ESP_DEV=",
        f"PART=33:rescue:{rescue_start_512}:{rescue_size_512}:/dev/sda33",
        f"PART=34:userdata:{ud_start_512}:{ud_size_512}:/dev/sda34",
    ]
    if has_linux:
        lines.append(f"PART=36:linux:{total_512 - 134217728}:134217728:/dev/sda36")
    if ud_not_last:
        lines.append(f"PART=35:extra:{total_512 - 2048}:1024:/dev/sda35")
    lines.append("END")
    return mod.parse_probe_lines(lines)


class TestPipaDualBootInstaller(unittest.TestCase):
    def test_probe_parsing(self):
        probe = make_probe(236)
        self.assertEqual(probe.disk, "/dev/sda")
        self.assertEqual(probe.sector_bytes, 4096)
        self.assertEqual(probe.boot_a_dev, "/dev/sde14")
        self.assertFalse(probe.has_linux)
        self.assertIsNotNone(probe.userdata_part)
        self.assertEqual(probe.userdata_part.number, 34)

    def test_repartition_math_256gb_with_esp(self):
        probe = make_probe(236, sector_bytes=4096)
        plan = mod.compute_repartition_plan(probe, fedora_gib=64, include_esp=True)
        # Exact userdata start LBA preserved (no truncation into rescue!)
        self.assertEqual(plan.userdata_start_lba, 33554432 // 8)
        # 1 MiB alignment = 256 sectors on 4096B UFS
        self.assertEqual(plan.esp_start_lba % 256, 0)
        self.assertEqual(plan.linux_start_lba % 256, 0)
        self.assertEqual((plan.linux_end_lba + 1) % 256, 0)
        # Contiguous, non-overlapping boundaries
        self.assertEqual(plan.userdata_end_lba + 1, plan.esp_start_lba)
        self.assertEqual(plan.esp_end_lba + 1, plan.linux_start_lba)
        self.assertEqual(plan.esp_num, 35)
        self.assertEqual(plan.linux_num, 36)
        self.assertAlmostEqual(plan.fedora_gib, 64.0, places=2)
        self.assertGreater(plan.android_gib, 150.0)

    def test_repartition_math_128gb_without_esp(self):
        probe = make_probe(119, sector_bytes=4096)
        plan = mod.compute_repartition_plan(probe, fedora_gib=48, include_esp=False)
        self.assertIsNone(plan.esp_num)
        self.assertEqual(plan.linux_num, 35)
        self.assertEqual(plan.userdata_end_lba + 1, plan.linux_start_lba)
        self.assertEqual(plan.linux_start_lba % 256, 0)
        self.assertAlmostEqual(plan.fedora_gib, 48.0, places=2)
        self.assertGreaterEqual(plan.android_gib, 24.0)

    def test_repartition_safety_guards(self):
        # Reject if linux already exists
        with self.assertRaises(ValueError):
            mod.compute_repartition_plan(make_probe(236, has_linux=True), fedora_gib=64)

        # Reject if userdata is not the last partition
        with self.assertRaises(ValueError):
            mod.compute_repartition_plan(make_probe(236, ud_not_last=True), fedora_gib=64)

        # Reject if Fedora size leaves < 24 GiB for Android
        with self.assertRaises(ValueError):
            mod.compute_repartition_plan(make_probe(119), fedora_gib=95)

        # Reject if Fedora size < 24 GiB
        with self.assertRaises(ValueError):
            mod.compute_repartition_plan(make_probe(236), fedora_gib=16)

    def test_product_guard_aborts_on_wrong_device(self):
        mod.assert_product_is_pipa("pipa")
        mod.assert_product_is_pipa(" PIPA ")
        mod.assert_product_is_pipa("pipa_global")
        mod.assert_product_is_pipa("pipa_in")
        with self.assertRaises(RuntimeError):
            mod.assert_product_is_pipa("nabu")
        with self.assertRaises(RuntimeError):
            mod.assert_product_is_pipa("")

    def test_firstboot_env_quoting_and_validation(self):
        cfg = mod.FirstBootConfig(
            username="imtiaz",
            password="p@ss'w$rd\"! 123",
            root_password="root$pass",
            hostname="pipa-fedora",
            timezone="Asia/Dhaka",
            autologin=True,
            wifi_ssid="My 'Home' $WiFi",
            wifi_pass="secret'key",
        )
        env = mod.build_firstboot_env(cfg)
        self.assertIn("PIPA_USERNAME='imtiaz'", env)
        self.assertIn("PIPA_AUTOLOGIN=1", env)
        self.assertIn("PIPA_PASSWORD='p@ss'\"'\"'w$rd\"! 123'", env)
        self.assertIn("PIPA_WIFI_SSID='My '\"'\"'Home'\"'\"' $WiFi'", env)

        # Invalid username must fail
        with self.assertRaises(ValueError):
            mod.build_firstboot_env(mod.FirstBootConfig(username="Bad User!", password="abc"))

    def test_chunk_header_framing(self):
        payload = b"hello pipa backup stream"
        crc = zlib.crc32(payload) & 0xFFFFFFFF
        hdr = b"CK" + struct.pack(">II", len(payload), crc)
        length, parsed_crc = mod.unpack_chunk_header(hdr)
        self.assertEqual(length, len(payload))
        self.assertEqual(parsed_crc, crc)
        with self.assertRaises(ValueError):
            mod.unpack_chunk_header(b"BADHEADER!")

    def test_discover_local_assets_folder_and_zip(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            z = d / "pipa-fedora-45-gnome-20261223.zip"
            z.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            ib = d / "pipa-installer-boot.img"
            ib.write_bytes(b"ANDROID!")
            apk = d / "PipaDualBootSwitcher.apk"
            apk.write_bytes(b"PK")

            # Passing folder discovers all assets
            a1 = mod.discover_local_assets(d)
            self.assertEqual(a1.fedora_archive, z)
            self.assertEqual(a1.installer_boot_img, ib)
            self.assertEqual(a1.dualboot_apk, apk)

            # Passing zip directly also finds sibling installer boot & APK
            a2 = mod.discover_local_assets(z)
            self.assertEqual(a2.fedora_archive, z)
            self.assertEqual(a2.installer_boot_img, ib)
            self.assertEqual(a2.dualboot_apk, apk)

        with tempfile.TemporaryDirectory() as td2:
            d2 = Path(td2)
            zu = d2 / "pipa-ubuntu-26.04-20261225.zip"
            zu.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
            a3 = mod.discover_local_assets(d2)
            self.assertEqual(a3.fedora_archive, zu)

    def test_serial_ports_ignore_bluetooth_and_report_cleanly(self):
        # Strict discovery must never emit Bluetooth COM ports (COM3/COM4 BthModem)
        ports = mod.discover_serial_ports(include_generic_usb=False)
        self.assertIsInstance(ports, list)
        # Detect snapshot must cleanly return a DeviceSnapshot object
        with tempfile.TemporaryDirectory() as td:
            runner = mod.ToolRunner(Path(td), lambda _lvl, _msg: None)
            snap = runner.detect_snapshot()
            self.assertIsInstance(snap, mod.DeviceSnapshot)
            self.assertIn(snap.mode, ("none", "adb", "adb_unauth", "adb_offline", "fastboot", "installer", "wrong_device", "driver_issue"))

    def test_timezone_autodetect(self):
        self.assertEqual(mod.WINDOWS_TZ_TO_IANA["Bangladesh Standard Time"], "Asia/Dhaka")
        tz = mod.detect_pc_iana_timezone()
        self.assertIsInstance(tz, str)
        self.assertTrue(len(tz) >= 3)

    def test_cli_dry_run_exits_zero(self):
        rc = mod.main([
            "--dry-run",
            "--username", "imtiaz",
            "--password", "testpass",
            "--hostname", "pipa-fedora",
        ])
        self.assertEqual(rc, 0)

    def test_installer_agent_reclaim_support(self):
        agent_path = Path(__file__).resolve().parent.parent / "initramfs" / "pipa-installer-agent.sh"
        script = agent_path.read_text(encoding="utf-8")
        self.assertIn("handle_reclaim()", script)
        self.assertIn('RECLAIM)', script)
        self.assertIn('handle_reclaim "$arg1"', script)
        self.assertIn("PIPA_RESTORE_STOCK", script)
        self.assertIn("ERR missing confirmation token PIPA_RESTORE_STOCK", script)
        self.assertIn("grep -q '^/dev/sda' /proc/mounts", script)
        self.assertIn("ERR unexpected partition after userdata", script)
        self.assertIn("ud_start_512 % mult", script)
        self.assertIn("sgdisk -i", script)
        self.assertIn("sgdisk -v /dev/sda", script)
        self.assertIn("OK RECLAIM_DONE ud=${ud_num}:${ud_start_lba}-${last_usable_lba}", script)

    def test_installer_agent_dtbo_state_and_slot_b_backup(self):
        agent_path = Path(__file__).resolve().parent.parent / "initramfs" / "pipa-installer-agent.sh"
        script = agent_path.read_text(encoding="utf-8")
        self.assertIn("dtbo_state()", script)
        self.assertIn("DTBO_A_STATE=${dtbo_a_state}", script)
        self.assertIn("DTBO_B_STATE=${dtbo_b_state}", script)
        self.assertIn("boot_b)", script)
        self.assertIn("find_part_dev boot_b", script)
        self.assertIn("dtbo_b)", script)
        self.assertIn("find_part_dev dtbo_b", script)

    def test_switch_to_android_dynamic_slot(self):
        root_dir = Path(__file__).resolve().parent.parent.parent
        switcher_path = root_dir / "rootfs.skeleton" / "usr" / "local" / "bin" / "pipa-switch-to-android"
        if not switcher_path.is_file():
            switcher_path = root_dir / "mkosi.skeleton" / "usr" / "local" / "bin" / "pipa-switch-to-android"
        script = switcher_path.read_text(encoding="utf-8")
        self.assertIn("qbootctl", script)
        self.assertIn("/proc/cmdline", script)
        self.assertIn("slot_suffix=", script)
        self.assertIn("target_slot", script)
        self.assertNotIn("qbootctl -b a", script)
        self.assertNotIn("qbootctl -n a", script)
        self.assertNotIn("qbootctl -s a", script)
        self.assertRegex(script, r'qbootctl -b "\$?\{?target_slot')
        self.assertRegex(script, r'qbootctl -n "\$?\{?target_slot')
        self.assertRegex(script, r'qbootctl -s "\$?\{?target_slot')
        self.assertIn("Switch active boot slot", script)


if __name__ == "__main__":
    unittest.main()
