use crate::models::DeviceSnapshot;
use crate::partition::{
    assert_product_is_pipa, is_pipa_identifier, opposite_slot, resolve_slots_from_signals,
};
use crate::release::download_file;
use crate::serial::{discover_serial_ports, PipaAgentClient};
use regex::Regex;
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{Duration, Instant};
use zip::ZipArchive;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x08000000;

fn parse_fastboot_bool(val: &str) -> Option<bool> {
    match val.trim().to_ascii_lowercase().as_str() {
        "yes" | "true" | "1" => Some(true),
        "no" | "false" | "0" => Some(false),
        _ => None,
    }
}

fn parse_fastboot_hex_bytes(val: &str) -> Option<u64> {
    let s = val.trim();
    if s.is_empty() {
        return None;
    }
    let parsed = if let Some(hex) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
        u64::from_str_radix(hex.trim(), 16).ok()?
    } else {
        s.parse::<u64>().ok()?
    };
    if parsed > 0 {
        Some(parsed)
    } else {
        None
    }
}

fn run_hidden_timeout(bin: &str, args: &[&str], timeout: Duration) -> Result<Output, String> {
    let mut cmd = Command::new(bin);
    cmd.args(args)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed running {}: {}", bin, e))?;

    let mut stdout_handle = child.stdout.take();
    let mut stderr_handle = child.stderr.take();
    let t_out = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut out) = stdout_handle {
            let _ = out.read_to_end(&mut buf);
        }
        buf
    });
    let t_err = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(ref mut err) = stderr_handle {
            let _ = err.read_to_end(&mut buf);
        }
        buf
    });

    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                let stdout = t_out.join().unwrap_or_default();
                let stderr = t_err.join().unwrap_or_default();
                return Ok(Output {
                    status,
                    stdout,
                    stderr,
                });
            }
            Ok(None) => {
                if start.elapsed() >= timeout {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = t_out.join();
                    let _ = t_err.join();
                    return Err(format!("Command {} {:?} timed out after {:?}", bin, args, timeout));
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(e) => {
                let _ = child.kill();
                let _ = t_out.join();
                let _ = t_err.join();
                return Err(format!("Failed waiting on {}: {}", bin, e));
            }
        }
    }
}

fn run_hidden(bin: &str, args: &[&str]) -> Result<Output, String> {
    run_hidden_timeout(bin, args, Duration::from_secs(30))
}

fn find_in_path(name: &str) -> Option<String> {
    let path_var = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path_var) {
        let full = dir.join(name);
        if full.is_file() {
            return Some(full.to_string_lossy().to_string());
        }
    }
    None
}

#[cfg(windows)]
fn winreg_fastboot_driver_warning() -> String {
    use winreg::enums::HKEY_LOCAL_MACHINE;
    use winreg::RegKey;

    let hklm = RegKey::predef(HKEY_LOCAL_MACHINE);
    if let Ok(usb) = hklm.open_subkey(r"SYSTEM\CurrentControlSet\Enum\USB") {
        for dev_id in usb.enum_keys().flatten() {
            let up = dev_id.to_ascii_uppercase();
            if !up.contains("VID_18D1&PID_D00D") && !up.contains("VID_2717") {
                continue;
            }
            if let Ok(vk) = usb.open_subkey(&dev_id) {
                for inst in vk.enum_keys().flatten() {
                    if let Ok(ik) = vk.open_subkey(&inst) {
                        let cfg: u32 = ik.get_value("ConfigFlags").unwrap_or(0);
                        let svc: String = ik.get_value("Service").unwrap_or_default();
                        if (cfg & 0x40) != 0 || (svc.is_empty() && up.contains("PID_D00D")) {
                            return "Fastboot USB driver missing (check Windows Update -> Optional Updates)".into();
                        }
                    }
                }
            }
        }
    }
    String::new()
}

#[cfg(not(windows))]
fn winreg_fastboot_driver_warning() -> String {
    String::new()
}

#[derive(Clone)]
pub struct ToolRunner {
    pub work_dir: PathBuf,
    pub adb: Option<String>,
    pub fastboot: Option<String>,
}

#[derive(Clone, Debug)]
pub struct FastbootCachedInfo {
    pub prod: String,
    pub slot: String,
    pub unlocked: Option<bool>,
    pub dualboot_status: String,
    pub linux_size_gib: Option<f64>,
    pub esp_present: Option<bool>,
}

#[derive(Clone, Debug)]
pub struct AdbCachedInfo {
    pub battery: Option<u8>,
    pub slot: Option<String>,
    pub dualboot_status: String,
    pub esp_present: Option<bool>,
    pub ts: Instant,
}

pub struct DevicePollCache {
    pub fb_cache: HashMap<String, FastbootCachedInfo>,
    pub adb_cache: HashMap<String, AdbCachedInfo>,
    pub serial_cache: Option<(String, bool, Instant)>,
    pub driver_warn: Option<(String, Instant)>,
}

impl Default for DevicePollCache {
    fn default() -> Self {
        Self {
            fb_cache: HashMap::new(),
            adb_cache: HashMap::new(),
            serial_cache: None,
            driver_warn: None,
        }
    }
}

fn parse_adb_devices_l_output(text: &str) -> Vec<HashMap<String, String>> {
    let mut devs = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty()
            || trimmed.starts_with('*')
            || trimmed.eq_ignore_ascii_case("List of devices attached")
        {
            continue;
        }
        let parts: Vec<&str> = trimmed.split_whitespace().collect();
        if parts.len() < 2 {
            continue;
        }
        let mut m = HashMap::new();
        m.insert("serial".into(), parts[0].into());
        m.insert("state".into(), parts[1].into());
        for tok in &parts[2..] {
            if let Some((k, v)) = tok.split_once(':') {
                m.insert(k.to_string(), v.to_string());
            }
        }
        devs.push(m);
    }
    devs
}

/// Queries the local ADB server TCP socket (`127.0.0.1:5037`) directly (<1 ms),
/// avoiding spawning `adb.exe` on every poll cycle.
pub fn query_adb_server_tcp(service: &str, timeout_ms: u64) -> Option<String> {
    let addr: SocketAddr = ([127, 0, 0, 1], 5037).into();
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(timeout_ms)).ok()?;
    let io_to = Some(Duration::from_millis(timeout_ms));
    let _ = stream.set_read_timeout(io_to);
    let _ = stream.set_write_timeout(io_to);

    let req = format!("{:04x}{}", service.len(), service);
    stream.write_all(req.as_bytes()).ok()?;

    let mut status = [0u8; 4];
    stream.read_exact(&mut status).ok()?;
    if &status != b"OKAY" {
        return None;
    }

    let mut len_hex = [0u8; 4];
    stream.read_exact(&mut len_hex).ok()?;
    let len_str = std::str::from_utf8(&len_hex).ok()?;
    let payload_len = usize::from_str_radix(len_str, 16).ok()?;
    if payload_len > 1024 * 1024 {
        return None;
    }
    let mut buf = vec![0u8; payload_len];
    stream.read_exact(&mut buf).ok()?;
    Some(String::from_utf8_lossy(&buf).to_string())
}

impl ToolRunner {
    pub fn new(work_dir: PathBuf) -> Self {
        let mut s = Self {
            work_dir,
            adb: None,
            fastboot: None,
        };
        s.refresh_tools();
        s
    }

    pub fn with_cached_tools(
        work_dir: PathBuf,
        adb: Option<String>,
        fastboot: Option<String>,
    ) -> Self {
        if adb.is_some() && fastboot.is_some() {
            Self {
                work_dir,
                adb,
                fastboot,
            }
        } else {
            Self::new(work_dir)
        }
    }

    pub fn refresh_tools(&mut self) -> (Option<String>, Option<String>) {
        let exe = if cfg!(windows) { ".exe" } else { "" };
        let mut cand_dirs = vec![self.work_dir.join("tools").join("platform-tools")];
        if cfg!(windows) {
            if let Some(la) = std::env::var_os("LOCALAPPDATA") {
                cand_dirs.push(PathBuf::from(la).join("Android").join("Sdk").join("platform-tools"));
            }
            cand_dirs.push(PathBuf::from(r"C:\adb"));
        } else if let Some(home) = std::env::var_os("HOME") {
            cand_dirs.push(PathBuf::from(home).join("Android").join("Sdk").join("platform-tools"));
        }

        self.adb = find_in_path(&format!("adb{}", exe));
        self.fastboot = find_in_path(&format!("fastboot{}", exe));

        for d in cand_dirs {
            if self.adb.is_none() {
                let p = d.join(format!("adb{}", exe));
                if p.is_file() {
                    self.adb = Some(p.to_string_lossy().to_string());
                }
            }
            if self.fastboot.is_none() {
                let p = d.join(format!("fastboot{}", exe));
                if p.is_file() {
                    self.fastboot = Some(p.to_string_lossy().to_string());
                }
            }
        }
        (self.adb.clone(), self.fastboot.clone())
    }

    pub async fn ensure_platform_tools<F>(&mut self, mut progress_cb: F) -> Result<(String, String), String>
    where
        F: FnMut(u64, u64, f64),
    {
        self.refresh_tools();
        if let (Some(a), Some(f)) = (&self.adb, &self.fastboot) {
            return Ok((a.clone(), f.clone()));
        }

        let url = if cfg!(target_os = "windows") {
            "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
        } else if cfg!(target_os = "macos") {
            "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip"
        } else {
            "https://dl.google.com/android/repository/platform-tools-latest-linux.zip"
        };

        let tools_dir = self.work_dir.join("tools");
        fs::create_dir_all(&tools_dir).map_err(|e| e.to_string())?;
        let zip_path = tools_dir.join("platform-tools.zip");

        download_file(url, &zip_path, |d, t, m| progress_cb(d, t, m)).await?;

        let f = File::open(&zip_path).map_err(|e| e.to_string())?;
        let mut za = ZipArchive::new(f).map_err(|e| e.to_string())?;
        for i in 0..za.len() {
            let mut entry = za.by_index(i).map_err(|e| e.to_string())?;
            let Some(rel) = entry.enclosed_name().map(|p| p.to_path_buf()) else {
                continue;
            };
            let target = tools_dir.join(rel);
            if entry.is_dir() {
                fs::create_dir_all(&target).map_err(|e| e.to_string())?;
            } else {
                if let Some(p) = target.parent() {
                    fs::create_dir_all(p).map_err(|e| e.to_string())?;
                }
                let mut out = File::create(&target).map_err(|e| e.to_string())?;
                std::io::copy(&mut entry, &mut out).map_err(|e| e.to_string())?;
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    let _ = fs::set_permissions(&target, fs::Permissions::from_mode(0o755));
                }
            }
        }
        let _ = fs::remove_file(&zip_path);

        self.refresh_tools();
        match (&self.adb, &self.fastboot) {
            (Some(a), Some(f)) => Ok((a.clone(), f.clone())),
            _ => Err("Failed locating adb/fastboot after extracting Platform Tools.".into()),
        }
    }

    pub fn adb_devices_detailed(&self) -> Vec<HashMap<String, String>> {
        if let Some(body) = query_adb_server_tcp("host:devices-l", 150) {
            return parse_adb_devices_l_output(&body);
        }
        let Some(adb) = &self.adb else {
            return Vec::new();
        };
        let Ok(out) = run_hidden_timeout(adb, &["devices", "-l"], Duration::from_secs(3)) else {
            return Vec::new();
        };
        let stdout = String::from_utf8_lossy(&out.stdout);
        parse_adb_devices_l_output(&stdout)
    }

    pub fn adb_devices(&self) -> Vec<String> {
        self.adb_devices_detailed()
            .into_iter()
            .filter(|d| d.get("state").map(|s| s == "device").unwrap_or(false))
            .filter_map(|d| d.get("serial").cloned())
            .collect()
    }

    /// Reads `ro.boot.slot_suffix`, dual-boot partition markers (when readable), and battery level in a single `adb shell` call.
    pub fn adb_probe_meta(&self) -> (Option<String>, Option<u8>, String, Option<bool>) {
        let Some(adb) = self.adb.as_ref() else {
            return (None, None, "unknown".into(), None);
        };
        let cmd = concat!(
            "echo PIPA_SLOT=$(getprop ro.boot.slot_suffix); ",
            "if [ -e /dev/block/by-name/linux ] || grep -qs '^PARTNAME=linux$' /sys/class/block/sda*/uevent 2>/dev/null; then ",
            "  echo PIPA_LINUX=1; ",
            "elif [ -r /dev/block/by-name ] || ls /sys/class/block/sda*/uevent >/dev/null 2>&1; then ",
            "  echo PIPA_LINUX=0; ",
            "else echo PIPA_LINUX=unknown; fi; ",
            "if [ -e /dev/block/by-name/esp ] || grep -qs '^PARTNAME=esp$' /sys/class/block/sda*/uevent 2>/dev/null; then ",
            "  echo PIPA_ESP=1; else echo PIPA_ESP=0; fi; ",
            "dumpsys battery"
        );
        let Ok(out) = run_hidden_timeout(adb, &["shell", cmd], Duration::from_secs(4)) else {
            return (None, None, "unknown".into(), None);
        };
        let txt = String::from_utf8_lossy(&out.stdout);
        let mut slot = None;
        let mut battery = None;
        let mut db_status = "unknown".to_string();
        let mut esp_present = None;
        for line in txt.lines() {
            let t = line.trim();
            if let Some(rest) = t.strip_prefix("PIPA_SLOT=") {
                let norm = rest.trim().trim_start_matches('_').to_ascii_lowercase();
                if norm == "a" || norm == "b" {
                    slot = Some(norm);
                }
            } else if let Some(rest) = t.strip_prefix("PIPA_LINUX=") {
                match rest.trim() {
                    "1" => db_status = "installed".into(),
                    "0" => db_status = "not_installed".into(),
                    _ => db_status = "unknown".into(),
                }
            } else if let Some(rest) = t.strip_prefix("PIPA_ESP=") {
                if rest.trim() == "1" {
                    esp_present = Some(true);
                } else if db_status == "not_installed" {
                    esp_present = Some(false);
                }
            } else if let Some(rest) = t.strip_prefix("level:") {
                if let Ok(v) = rest.trim().parse::<u8>() {
                    battery = Some(v);
                }
            }
        }
        (slot, battery, db_status, esp_present)
    }

    pub fn adb_slot_and_battery(&self) -> (Option<String>, Option<u8>) {
        let (s, b, _, _) = self.adb_probe_meta();
        (s, b)
    }

    pub fn adb_battery_pct(&self) -> Option<u8> {
        self.adb_slot_and_battery().1
    }

    pub fn adb_slot_suffix(&self) -> Option<String> {
        let adb = self.adb.as_ref()?;
        let out = run_hidden_timeout(
            adb,
            &["shell", "getprop", "ro.boot.slot_suffix"],
            Duration::from_secs(3),
        )
        .ok()?;
        if !out.status.success() {
            return None;
        }
        let raw = String::from_utf8_lossy(&out.stdout)
            .trim()
            .trim_start_matches('_')
            .to_ascii_lowercase();
        match raw.as_str() {
            "a" | "b" => Some(raw),
            _ => None,
        }
    }

    pub fn fastboot_devices(&self) -> Vec<String> {
        let Some(fb) = &self.fastboot else {
            return Vec::new();
        };
        let Ok(out) = run_hidden_timeout(fb, &["devices"], Duration::from_secs(2)) else {
            return Vec::new();
        };
        let stdout = String::from_utf8_lossy(&out.stdout);
        let mut devs = Vec::new();
        for line in stdout.lines() {
            let parts: Vec<&str> = line.trim().split_whitespace().collect();
            if parts.len() >= 2 && parts[1].to_ascii_lowercase().contains("fastboot") {
                devs.push(parts[0].to_string());
            }
        }
        devs
    }

    pub fn fastboot_getvar(&self, var: &str) -> String {
        let Some(fb) = &self.fastboot else {
            return String::new();
        };
        let Ok(out) = run_hidden_timeout(fb, &["getvar", var], Duration::from_secs(3)) else {
            return String::new();
        };
        let combined = format!(
            "{}\n{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        let pat = format!(r"(?i)^\s*{}\s*:\s*(.*)$", regex::escape(var));
        let re = Regex::new(&pat).unwrap();
        for line in combined.lines() {
            if let Some(cap) = re.captures(line) {
                return cap[1].trim().to_string();
            }
        }
        String::new()
    }

    pub fn verify_pipa_fastboot(&self) -> Result<String, String> {
        let prod = self.fastboot_getvar("product");
        assert_product_is_pipa(&prod)?;
        Ok(self.fastboot_getvar("current-slot"))
    }

    pub fn verify_bootloader_unlocked(&self) -> Result<(), String> {
        if self.fastboot_devices().is_empty() {
            return Ok(());
        }
        let unlocked = self.fastboot_getvar("unlocked");
        match unlocked.trim().to_ascii_lowercase().as_str() {
            "no" | "false" | "0" => Err(
                "Bootloader is LOCKED (unlocked=no). Unlock Xiaomi Pad 6 bootloader via Mi Unlock before proceeding."
                    .into(),
            ),
            _ => Ok(()),
        }
    }

    pub fn check_adb_battery_min(&self, min_pct: u8) -> Result<(), String> {
        if !self.adb_devices().is_empty() {
            if let Some(pct) = self.adb_battery_pct() {
                if pct < min_pct {
                    return Err(format!(
                        "Battery is {}% (below {}% minimum). Charge your Pad 6 before repartitioning or flashing.",
                        pct, min_pct
                    ));
                }
            }
        }
        Ok(())
    }

    pub fn detect_snapshot(&mut self) -> DeviceSnapshot {
        self.refresh_tools();
        let mut cache = DevicePollCache::default();
        self.detect_snapshot_fast(&mut cache)
    }

    pub fn detect_snapshot_fast(&mut self, cache: &mut DevicePollCache) -> DeviceSnapshot {
        if self.adb.is_none() || self.fastboot.is_none() {
            self.refresh_tools();
        }
        let (def_android, def_linux, def_source) = resolve_slots_from_signals(None, None, None, None);
        let mut snap = DeviceSnapshot {
            mode: "none".into(),
            adb_state: "none".into(),
            android_slot: def_android,
            linux_slot: def_linux,
            slot_source: def_source,
            dualboot_status: "unknown".into(),
            adb_path: self.adb.clone(),
            fastboot_path: self.fastboot.clone(),
            headline: "No tablet detected".into(),
            detail: "Connect Xiaomi Pad 6 via USB data cable".into(),
            hint: "Enable USB Debugging in Android, or hold Volume Down + Power for Fastboot.".into(),
            ..Default::default()
        };

        // Run serial registry check, Fastboot probe, and ADB TCP/CLI query in parallel.
        let (ports, fb, adb_all) = std::thread::scope(|s| {
            let h_ports = s.spawn(|| discover_serial_ports(false));
            let h_fb = s.spawn(|| self.fastboot_devices());
            let h_adb = s.spawn(|| self.adb_devices_detailed());
            (
                h_ports.join().unwrap_or_default(),
                h_fb.join().unwrap_or_default(),
                h_adb.join().unwrap_or_default(),
            )
        });

        if let Some(p) = ports.first() {
            snap.serial_port = p.clone();
        }

        // Evict stale Fastboot / ADB / Serial entries immediately on disconnect so reconnections stay fresh.
        cache.fb_cache.retain(|k, _| fb.contains(k));
        if let Some((ref p, _, _)) = cache.serial_cache {
            if !ports.iter().any(|cur| cur == p) {
                cache.serial_cache = None;
            }
        }
        let active_adb_serials: Vec<&str> = adb_all
            .iter()
            .filter(|d| d.get("state").map(|s| s == "device").unwrap_or(false))
            .filter_map(|d| d.get("serial").map(|s| s.as_str()))
            .collect();
        cache
            .adb_cache
            .retain(|k, _| active_adb_serials.contains(&k.as_str()));

        if let Some(ser) = fb.first() {
            snap.fastboot_serial = ser.clone();
            let cached_fb = if let Some(cached) = cache.fb_cache.get(ser) {
                cached.clone()
            } else {
                let p = self.fastboot_getvar("product");
                let s = self.fastboot_getvar("current-slot");
                let u = parse_fastboot_bool(&self.fastboot_getvar("unlocked"));
                let lx_bytes = parse_fastboot_hex_bytes(&self.fastboot_getvar("partition-size:linux"));
                let esp_bytes = parse_fastboot_hex_bytes(&self.fastboot_getvar("partition-size:esp"));
                let (db_status, lx_gib, esp_pres) = if let Some(b) = lx_bytes {
                    (
                        "installed".to_string(),
                        Some(b as f64 / 1_073_741_824.0),
                        Some(esp_bytes.is_some()),
                    )
                } else if !p.is_empty() {
                    ("not_installed".to_string(), None, Some(false))
                } else {
                    ("unknown".to_string(), None, None)
                };
                let entry = FastbootCachedInfo {
                    prod: p,
                    slot: s,
                    unlocked: u,
                    dualboot_status: db_status,
                    linux_size_gib: lx_gib,
                    esp_present: esp_pres,
                };
                if !entry.prod.is_empty() {
                    cache.fb_cache.insert(ser.clone(), entry.clone());
                }
                entry
            };
            let prod = cached_fb.prod;
            let slot = cached_fb.slot;
            let unlocked = cached_fb.unlocked;
            snap.fastboot_product = prod.clone();
            snap.fastboot_slot = slot.clone();
            snap.fastboot_unlocked = unlocked;
            snap.dualboot_status = cached_fb.dualboot_status;
            snap.linux_size_gib = cached_fb.linux_size_gib;
            snap.esp_present = cached_fb.esp_present;
            if !prod.is_empty() && !is_pipa_identifier(&prod) {
                snap.mode = "wrong_device".into();
                snap.headline = format!("Wrong Device ({})", prod);
                snap.detail = format!("Fastboot {} · expected pipa", ser);
                snap.hint = "Disconnect non-pipa devices before proceeding.".into();
            } else {
                snap.mode = "fastboot".into();
                let fb_slot_opt = if slot.trim().is_empty() {
                    None
                } else {
                    Some(slot.as_str())
                };
                let (android_slot, linux_slot, slot_source) =
                    resolve_slots_from_signals(None, None, fb_slot_opt, None);
                snap.android_slot = android_slot;
                snap.linux_slot = linux_slot;
                snap.slot_source = slot_source;
                let slot_txt = if slot.is_empty() {
                    String::new()
                } else {
                    format!(" · Slot {}", slot.to_ascii_uppercase())
                };
                snap.headline = format!("Fastboot · Xiaomi Pad 6{}", slot_txt);
                let db_txt = match (snap.dualboot_status.as_str(), snap.linux_size_gib) {
                    ("installed", Some(g)) => format!(" · Dual-Boot {:.1} GiB", g),
                    ("installed", None) => " · Dual-Boot Detected".to_string(),
                    _ => String::new(),
                };
                snap.detail = format!(
                    "Serial {} · product={}{}",
                    ser,
                    if prod.is_empty() { "pipa" } else { &prod },
                    db_txt
                );
                snap.hint = if unlocked == Some(false) {
                    "WARNING: Bootloader is LOCKED (unlocked=no). Unlock Xiaomi Pad 6 bootloader via Mi Unlock before flashing or booting.".into()
                } else if snap.dualboot_status == "installed" {
                    "Existing Dual-Boot linux partition detected! Step 2 Probe will verify slots & Step 3 will auto-skip repartitioning.".into()
                } else {
                    "Ready! You can probe/backup or flash directly from Fastboot.".into()
                };
            }
            return snap;
        }

        if !snap.serial_port.is_empty() {
            let is_installer = match &cache.serial_cache {
                Some((cached_port, ok, ts))
                    if cached_port == &snap.serial_port
                        && ts.elapsed() < Duration::from_secs(4) =>
                {
                    *ok
                }
                _ => {
                    let ok = crate::serial::probe_installer_ping(&snap.serial_port);
                    cache.serial_cache = Some((snap.serial_port.clone(), ok, Instant::now()));
                    ok
                }
            };
            if is_installer {
                snap.mode = "installer".into();
                snap.headline = format!("Pipa Installer Active ({})", snap.serial_port);
                snap.detail = "Zero-TWRP USB Gadget (VID_0525)".into();
                snap.hint = "RAM-only installer running on Pad 6 — ready for probe, backup, repartition, or provision.".into();
            } else {
                snap.mode = "fedora_os".into();
                snap.dualboot_status = "booted_linux".into();
                snap.esp_present = Some(true);
                snap.headline = format!("Ubuntu Linux Dual-Boot ({})", snap.serial_port);
                snap.detail = "Booted Ubuntu USB Gadget (VID_0525) · Dual-Boot Active".into();
                snap.hint = "Use 'Switch to Android' inside Ubuntu, or hold Vol Down + Power for Fastboot.".into();
            }
            return snap;
        }

        if let Some(d) = adb_all.first() {
            let ser = d.get("serial").cloned().unwrap_or_default();
            let st = d.get("state").cloned().unwrap_or_default();
            let prod = d.get("product").cloned().unwrap_or_default();
            let dev = d.get("device").cloned().unwrap_or_default();
            let model = d.get("model").cloned().unwrap_or_default();
            snap.adb_serial = ser.clone();
            snap.adb_state = st.clone();
            snap.adb_product = if !dev.is_empty() { dev.clone() } else { prod.clone() };
            snap.adb_model = model.clone();

            if st == "device" {
                let id_check = if !dev.is_empty() { &dev } else { &prod };
                if !id_check.is_empty() && !(is_pipa_identifier(&dev) || is_pipa_identifier(&prod)) {
                    snap.mode = "wrong_device".into();
                    snap.headline = format!("Wrong ADB Device ({})", id_check);
                    snap.detail = format!("{} (expected pipa)", if model.is_empty() { &ser } else { &model });
                    snap.hint = "Disconnect other Android devices so only Xiaomi Pad 6 is connected.".into();
                } else {
                    snap.mode = "adb".into();
                    let adb_cached = match cache.adb_cache.get(&ser) {
                        Some(entry) if entry.ts.elapsed() < Duration::from_secs(15) => entry.clone(),
                        _ => {
                            let (s, b, db, esp) = self.adb_probe_meta();
                            let entry = AdbCachedInfo {
                                battery: b,
                                slot: s,
                                dualboot_status: db,
                                esp_present: esp,
                                ts: Instant::now(),
                            };
                            cache.adb_cache.insert(ser.clone(), entry.clone());
                            entry
                        }
                    };
                    snap.battery_pct = adb_cached.battery;
                    snap.dualboot_status = adb_cached.dualboot_status;
                    snap.esp_present = adb_cached.esp_present;
                    let (android_slot, linux_slot, slot_source) =
                        resolve_slots_from_signals(adb_cached.slot.as_deref(), None, None, None);
                    snap.android_slot = android_slot;
                    snap.linux_slot = linux_slot;
                    snap.slot_source = slot_source;
                    snap.headline = format!("Android ADB · Pad 6 ({})", ser);
                    let bat_str = snap
                        .battery_pct
                        .map(|b| format!(" · {}% Battery", b))
                        .unwrap_or_default();
                    let db_str = if snap.dualboot_status == "installed" {
                        " · Dual-Boot Installed"
                    } else {
                        ""
                    };
                    snap.detail = format!(
                        "{} ({}){}{}",
                        if model.is_empty() { "23043RP34G" } else { &model },
                        if !prod.is_empty() { &prod } else { "pipa" },
                        bat_str,
                        db_str
                    );
                    snap.hint = if snap.dualboot_status == "installed" {
                        "Existing Dual-Boot linux partition detected — Safe Update Mode available in Step 3.".into()
                    } else {
                        "Connected cleanly! Ready for Probe, Backup, Flash, or APK install.".into()
                    };
                }
            } else if st == "unauthorized" {
                snap.mode = "adb_unauth".into();
                snap.headline = "ADB Unauthorized".into();
                snap.detail = format!("Serial {} awaiting USB debugging trust", ser);
                snap.hint = "Unlock tablet screen and tap 'Allow USB Debugging' (Always allow).".into();
            } else {
                snap.mode = "adb_offline".into();
                snap.headline = format!("ADB {} ({})", st, ser);
                snap.detail = "Reconnect USB cable or toggle USB Debugging".into();
                snap.hint = "Or hold Volume Down + Power to boot straight into Fastboot.".into();
            }
            return snap;
        }

        let drv = match &cache.driver_warn {
            Some((msg, ts)) if ts.elapsed() < Duration::from_secs(3) => msg.clone(),
            _ => {
                let msg = winreg_fastboot_driver_warning();
                cache.driver_warn = Some((msg.clone(), Instant::now()));
                msg
            }
        };
        if !drv.is_empty() {
            snap.mode = "driver_issue".into();
            snap.driver_warning = drv.clone();
            snap.headline = "USB Driver Needed".into();
            snap.detail = drv;
            snap.hint = "Open Windows Update -> Advanced options -> Optional updates and install Google/Xiaomi Bootloader Interface.".into();
        }
        snap
    }

    pub fn reboot_adb_to_bootloader(&self) -> Result<(), String> {
        let adb = self.adb.as_ref().ok_or("adb not found")?;
        let out = run_hidden(adb, &["reboot", "bootloader"])?;
        if !out.status.success() {
            return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
        }
        Ok(())
    }

    pub fn reboot_adb_to_recovery(&self) -> Result<(), String> {
        let adb = self.adb.as_ref().ok_or("adb not found")?;
        let out = run_hidden_timeout(adb, &["reboot", "recovery"], Duration::from_secs(15))?;
        if !out.status.success() {
            return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
        }
        Ok(())
    }

    pub fn wait_for_fastboot(&self, timeout_secs: u64) -> Result<String, String> {
        let deadline = Instant::now() + Duration::from_secs(timeout_secs);
        while Instant::now() < deadline {
            let devs = self.fastboot_devices();
            if let Some(d) = devs.first() {
                return Ok(d.clone());
            }
            std::thread::sleep(Duration::from_millis(800));
        }
        Err("Tablet not detected in Fastboot mode. Hold Volume Down + Power until FASTBOOT appears.".into())
    }

    pub fn fastboot_set_active(&self, slot: &str) -> Result<(), String> {
        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let out = run_hidden(fb, &["set_active", slot])?;
        if !out.status.success() {
            return Err(format!(
                "fastboot set_active {} failed: {}",
                slot,
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        Ok(())
    }

    pub fn fastboot_erase(&self, part: &str) -> Result<(), String> {
        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let out = run_hidden(fb, &["erase", part])?;
        if !out.status.success() {
            return Err(format!(
                "fastboot erase {} failed: {}",
                part,
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        Ok(())
    }

    pub fn fastboot_flash(&self, part: &str, img: &Path) -> Result<(), String> {
        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let img_str = img.to_string_lossy().to_string();
        let out = run_hidden_timeout(fb, &["flash", part, &img_str], Duration::from_secs(600))?;
        if !out.status.success() {
            return Err(format!(
                "fastboot flash {} failed: {}",
                part,
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        Ok(())
    }

    pub fn fastboot_reboot(&self) -> Result<(), String> {
        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let _ = run_hidden_timeout(fb, &["reboot"], Duration::from_secs(10))?;
        std::thread::sleep(Duration::from_millis(600));
        Ok(())
    }

    pub fn fastboot_reboot_recovery(&self) -> Result<(), String> {
        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let out = run_hidden_timeout(fb, &["reboot", "recovery"], Duration::from_secs(15))?;
        if !out.status.success() {
            return Err(format!(
                "fastboot reboot recovery failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        std::thread::sleep(Duration::from_millis(600));
        Ok(())
    }

    pub fn fastboot_boot_ram<F>(
        &self,
        boot_img: &Path,
        target_slot: &str,
        allow_erase_target_dtbo: bool,
        mut log: F,
    ) -> Result<(), String>
    where
        F: FnMut(&str, &str),
    {
        let trimmed_target = target_slot
            .trim()
            .trim_start_matches('_')
            .to_ascii_lowercase();
        let target = if trimmed_target.is_empty() {
            "b".to_string()
        } else if trimmed_target == "a" || trimmed_target == "b" {
            trimmed_target
        } else {
            return Err(format!(
                "Invalid target slot '{}': expected 'a' or 'b'.",
                target_slot
            ));
        };

        let fb = self.fastboot.as_ref().ok_or("fastboot not found")?;
        let slot = self.verify_pipa_fastboot()?;
        log(
            "OK",
            &format!(
                "Verified Xiaomi Pad 6 (product=pipa, current-slot={})",
                if slot.is_empty() { "?" } else { &slot }
            ),
        );

        let current_norm = slot.trim().trim_start_matches('_').to_ascii_lowercase();
        let target_upper = target.to_ascii_uppercase();
        let android_upper = opposite_slot(&target).to_ascii_uppercase();
        if !current_norm.is_empty() && current_norm != target {
            log(
                "INFO",
                &format!(
                    "Switching temporarily from Slot '{}' to Slot {} for mainline RAM boot (Slot {} untouched)...",
                    slot, target_upper, android_upper
                ),
            );
            self.fastboot_set_active(&target)?;
        }

        let img_str = boot_img.to_string_lossy().to_string();
        log(
            "INFO",
            &format!(
                "Booting RAM-only {}...",
                boot_img.file_name().unwrap_or_default().to_string_lossy()
            ),
        );
        let out = run_hidden(fb, &["boot", &img_str])?;
        if !out.status.success() {
            return Err(format!(
                "fastboot boot failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }

        if allow_erase_target_dtbo {
            let dtbo_part = format!("dtbo_{}", target);
            let t0 = Instant::now();
            while t0.elapsed() < Duration::from_secs(11) {
                if !discover_serial_ports(false).is_empty() {
                    return Ok(());
                }
                if t0.elapsed() >= Duration::from_secs(6)
                    && !self.fastboot_devices().is_empty()
                    && !self.fastboot_getvar("product").is_empty()
                {
                    log(
                        "WARN",
                        &format!(
                            "Stock {} prevented mainline boot; clearing {} (Slot {} only) & retrying...",
                            dtbo_part, dtbo_part, target_upper
                        ),
                    );
                    self.fastboot_erase(&dtbo_part)?;
                    self.fastboot_set_active(&target)?;
                    let out2 = run_hidden(fb, &["boot", &img_str])?;
                    if !out2.status.success() {
                        return Err(format!(
                            "fastboot boot retry failed: {}",
                            String::from_utf8_lossy(&out2.stderr).trim()
                        ));
                    }
                    return Ok(());
                }
                std::thread::sleep(Duration::from_millis(800));
            }
        }
        Ok(())
    }

    pub fn wait_for_agent(&self, timeout_secs: u64) -> Result<String, String> {
        let deadline = Instant::now() + Duration::from_secs(timeout_secs);
        while Instant::now() < deadline {
            for port in discover_serial_ports(true) {
                if let Ok(mut cli) = PipaAgentClient::connect(&port) {
                    if cli.ping(2).is_ok() {
                        return Ok(port);
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(900));
        }
        Err("Installer USB serial port did not appear. Check USB data cable.".into())
    }

    pub fn adb_install_apk(&self, apk: &Path) -> Result<(), String> {
        let adb = self.adb.as_ref().ok_or("adb not found")?;
        let s = apk.to_string_lossy().to_string();
        let out = run_hidden(adb, &["install", "-r", &s])?;
        if !out.status.success() {
            return Err(format!(
                "adb install failed: {}",
                String::from_utf8_lossy(&out.stderr).trim()
            ));
        }
        Ok(())
    }

    pub fn fix_hyperos_brightness(&self) -> Result<(), String> {
        let adb = self.adb.as_ref().ok_or("adb not found")?;
        if self.adb_devices().is_empty() {
            return Err("No Android device connected via ADB.".into());
        }
        run_hidden(adb, &["shell", "input", "keyevent", "KEYCODE_WAKEUP"])?;
        std::thread::sleep(Duration::from_millis(500));
        run_hidden(adb, &["shell", "input", "keyevent", "KEYCODE_SLEEP"])?;
        std::thread::sleep(Duration::from_millis(2800));
        run_hidden(adb, &["shell", "input", "keyevent", "KEYCODE_WAKEUP"])?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::parse_fastboot_hex_bytes;

    #[test]
    fn test_parse_fastboot_hex_bytes() {
        assert_eq!(parse_fastboot_hex_bytes("0x1000000000"), Some(68_719_476_736));
        assert_eq!(parse_fastboot_hex_bytes("0x8000000"), Some(134_217_728));
        assert_eq!(parse_fastboot_hex_bytes("0x0"), None);
        assert_eq!(parse_fastboot_hex_bytes("0"), None);
        assert_eq!(parse_fastboot_hex_bytes(""), None);
        assert_eq!(parse_fastboot_hex_bytes("FAILED"), None);
    }
}
