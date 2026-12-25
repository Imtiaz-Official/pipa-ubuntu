pub mod device;
pub mod models;
pub mod partition;
pub mod release;
pub mod serial;

use crate::device::{DevicePollCache, ToolRunner};
use crate::models::{
    BackupFileResult, BackupSummary, DeviceSnapshot, FirstBootConfig, LatestReleaseMeta,
    LocalReleaseAssets, LogEvent, ProbeInfo, ProgressEvent, RepartitionPlan,
};
use crate::partition::{
    build_firstboot_env, compute_repartition_plan, detect_pc_iana_timezone,
    resolve_slots_from_signals,
};
use crate::release::{
    auto_scan_pc_assets, compute_file_sha256, discover_local_assets, download_file,
    extract_fedora_images, fetch_latest_release,
};
use crate::serial::{discover_serial_ports, PipaAgentClient};
use chrono::Local;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, State};

pub struct AppState {
    pub work_dir: PathBuf,
    pub exe_dir: Option<PathBuf>,
    pub poll_cache: Mutex<DevicePollCache>,
    pub tool_paths: Mutex<(Option<String>, Option<String>)>,
    pub agent_port: Mutex<Option<String>>,
    pub last_probe: Mutex<Option<ProbeInfo>>,
    pub last_backup_dir: Mutex<Option<String>>,
    pub detected_android_slot: Mutex<Option<String>>,
    pub manual_android_slot: Mutex<Option<String>>,
    pub action_in_progress: AtomicBool,
    pub usb_wake: Arc<(Mutex<u64>, Condvar)>,
}

impl AppState {
    pub fn new() -> Self {
        let work_dir = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.to_path_buf()));
        let init_runner = ToolRunner::new(work_dir.clone());
        let tool_paths = (init_runner.adb, init_runner.fastboot);
        Self {
            work_dir,
            exe_dir,
            poll_cache: Mutex::new(DevicePollCache::default()),
            tool_paths: Mutex::new(tool_paths),
            agent_port: Mutex::new(None),
            last_probe: Mutex::new(None),
            last_backup_dir: Mutex::new(None),
            detected_android_slot: Mutex::new(None),
            manual_android_slot: Mutex::new(None),
            action_in_progress: AtomicBool::new(false),
            usb_wake: Arc::new((Mutex::new(0), Condvar::new())),
        }
    }

    pub fn notify_usb_poll(&self) {
        if let Ok(mut seq) = self.usb_wake.0.lock() {
            *seq = seq.wrapping_add(1);
            self.usb_wake.1.notify_all();
        }
    }
}

struct ActionGuard<'a>(&'a AppState);

impl<'a> ActionGuard<'a> {
    fn acquire(st: &'a AppState) -> Self {
        st.action_in_progress.store(true, Ordering::Release);
        Self(st)
    }
}

impl Drop for ActionGuard<'_> {
    fn drop(&mut self) {
        self.0.action_in_progress.store(false, Ordering::Release);
        self.0.notify_usb_poll();
    }
}

fn resolve_app_slots(st: &AppState, runner: &ToolRunner) -> (String, String, String) {
    if let Some(s) = runner.adb_slot_suffix() {
        *st.detected_android_slot.lock().unwrap() = Some(s);
    }

    let detected = st.detected_android_slot.lock().unwrap().clone();
    let probe = st.last_probe.lock().unwrap().clone();
    let manual = st.manual_android_slot.lock().unwrap().clone();

    let probe_locked = probe.as_ref().is_some_and(|p| {
        p.has_linux
            && ((p.dtbo_a_state.eq_ignore_ascii_case("stock")
                && p.dtbo_b_state.eq_ignore_ascii_case("empty"))
                || (p.dtbo_b_state.eq_ignore_ascii_case("stock")
                    && p.dtbo_a_state.eq_ignore_ascii_case("empty")))
    });

    let fb_slot = if manual.is_none()
        && detected.is_none()
        && !probe_locked
        && !runner.fastboot_devices().is_empty()
    {
        let s = runner.fastboot_getvar("current-slot");
        let trimmed = s.trim().to_string();
        if trimmed.is_empty() {
            None
        } else {
            Some(trimmed)
        }
    } else {
        None
    };

    resolve_slots_from_signals(
        detected.as_deref(),
        probe.as_ref(),
        fb_slot.as_deref(),
        manual.as_deref(),
    )
}

fn emit_log(app: &AppHandle, level: &str, msg: &str) {
    let _ = app.emit(
        "pipa://log",
        LogEvent {
            level: level.to_string(),
            message: msg.to_string(),
            timestamp: Local::now().format("%H:%M:%S").to_string(),
        },
    );
}

fn emit_progress(
    app: &AppHandle,
    percent: f64,
    message: &str,
    speed_mbps: Option<f64>,
    eta_secs: Option<u64>,
) {
    let _ = app.emit(
        "pipa://progress",
        ProgressEvent {
            percent: percent.clamp(0.0, 100.0),
            message: message.to_string(),
            speed_mbps,
            eta_secs,
        },
    );
}

fn compute_snapshot_sync(st: &AppState) -> Result<DeviceSnapshot, String> {
    let (adb_path, fb_path) = {
        let guard = st.tool_paths.lock().map_err(|e| e.to_string())?;
        guard.clone()
    };
    let mut runner = ToolRunner::with_cached_tools(st.work_dir.clone(), adb_path, fb_path);
    if runner.adb.is_some() || runner.fastboot.is_some() {
        if let Ok(mut guard) = st.tool_paths.lock() {
            if guard.0.is_none() {
                guard.0 = runner.adb.clone();
            }
            if guard.1.is_none() {
                guard.1 = runner.fastboot.clone();
            }
        }
    }
    let mut snap = {
        let mut cache = st.poll_cache.lock().map_err(|e| e.to_string())?;
        runner.detect_snapshot_fast(&mut cache)
    };
    if snap.slot_source == "adb" && !snap.android_slot.is_empty() {
        *st.detected_android_slot.lock().map_err(|e| e.to_string())? =
            Some(snap.android_slot.clone());
    }
    let detected = st
        .detected_android_slot
        .lock()
        .map_err(|e| e.to_string())?
        .clone();
    let probe = st.last_probe.lock().map_err(|e| e.to_string())?.clone();
    let manual = st
        .manual_android_slot
        .lock()
        .map_err(|e| e.to_string())?
        .clone();
    let fb_slot = if snap.fastboot_slot.trim().is_empty() {
        None
    } else {
        Some(snap.fastboot_slot.as_str())
    };
    let (android_slot, linux_slot, slot_source) = resolve_slots_from_signals(
        detected.as_deref(),
        probe.as_ref(),
        fb_slot,
        manual.as_deref(),
    );
    snap.android_slot = android_slot;
    snap.linux_slot = linux_slot;
    snap.slot_source = slot_source;
    if snap.dualboot_status != "booted_linux" {
        if let Some(ref p) = probe {
            if p.has_linux {
                snap.dualboot_status = "installed".into();
                snap.esp_present = Some(!p.esp_dev.is_empty());
                if snap.linux_size_gib.is_none() {
                    snap.linux_size_gib = p
                        .partitions
                        .iter()
                        .find(|pt| pt.name == "linux")
                        .map(|pt| pt.size_gib);
                }
            } else if snap.dualboot_status == "unknown" {
                snap.dualboot_status = "not_installed".into();
                snap.esp_present = Some(!p.esp_dev.is_empty());
            }
        }
    }
    Ok(snap)
}

fn snapshot_signature(s: &DeviceSnapshot) -> String {
    format!(
        "{}|{}|{}|{:?}|{}|{}|{:?}|{}|{}|{}|{}|{}|{}|{:?}|{:?}|{:?}|{}|{}",
        s.mode,
        s.adb_serial,
        s.adb_state,
        s.battery_pct,
        s.fastboot_serial,
        s.fastboot_slot,
        s.fastboot_unlocked,
        s.serial_port,
        s.driver_warning,
        s.android_slot,
        s.linux_slot,
        s.slot_source,
        s.dualboot_status,
        s.linux_size_gib,
        s.adb_path,
        s.fastboot_path,
        s.headline,
        s.detail
    )
}

fn spawn_usb_watchers(app: AppHandle, st: Arc<AppState>) {
    // 1. Instant ADB daemon push listener (`host:track-devices`, <10 ms on USB plug/unplug).
    let st_adb = st.clone();
    std::thread::Builder::new()
        .name("adb-track-devices".into())
        .spawn(move || loop {
            let addr: SocketAddr = ([127, 0, 0, 1], 5037).into();
            if let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) {
                let _ = stream.set_read_timeout(None);
                let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
                if stream.write_all(b"0012host:track-devices").is_ok() {
                    let mut ack = [0u8; 4];
                    if stream.read_exact(&mut ack).is_ok() && &ack == b"OKAY" {
                        loop {
                            let mut len_hex = [0u8; 4];
                            if stream.read_exact(&mut len_hex).is_err() {
                                break;
                            }
                            let Ok(len_str) = std::str::from_utf8(&len_hex) else {
                                break;
                            };
                            let Ok(n) = usize::from_str_radix(len_str, 16) else {
                                break;
                            };
                            if n > 1024 * 1024 {
                                break;
                            }
                            let mut payload = vec![0u8; n];
                            if n > 0 && stream.read_exact(&mut payload).is_err() {
                                break;
                            }
                            st_adb.notify_usb_poll();
                        }
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(900));
        })
        .ok();

    // 2. Fast Fastboot / Serial / ADB state emitter (250 ms max sweep, instant wakeup on notify).
    std::thread::Builder::new()
        .name("usb-snapshot-watcher".into())
        .spawn(move || {
            let mut last_sig = String::new();
            let mut seen_seq: u64 = 0;
            loop {
                if !st.action_in_progress.load(Ordering::Acquire) {
                    if let Ok(snap) = compute_snapshot_sync(&st) {
                        let sig = snapshot_signature(&snap);
                        if sig != last_sig {
                            last_sig = sig;
                            let _ = app.emit("pipa://snapshot", &snap);
                        }
                    }
                }
                let Ok(mut guard) = st.usb_wake.0.lock() else {
                    std::thread::sleep(Duration::from_millis(250));
                    continue;
                };
                if *guard == seen_seq {
                    let (new_guard, _) = st
                        .usb_wake
                        .1
                        .wait_timeout(guard, Duration::from_millis(250))
                        .unwrap_or_else(|e| e.into_inner());
                    guard = new_guard;
                }
                seen_seq = *guard;
            }
        })
        .ok();
}

#[tauri::command]
async fn get_device_snapshot(state: State<'_, Arc<AppState>>) -> Result<DeviceSnapshot, String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || compute_snapshot_sync(&st))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn set_android_slot_override(
    slot: Option<String>,
    state: State<'_, Arc<AppState>>,
) -> Result<(), String> {
    let normalized = match slot {
        None => None,
        Some(raw) => {
            let trimmed = raw.trim().trim_start_matches('_').to_ascii_lowercase();
            match trimmed.as_str() {
                "" | "auto" => None,
                "a" | "b" => Some(trimmed),
                _ => {
                    return Err(format!(
                        "Invalid Android slot '{}': expected 'a', 'b', or 'auto'.",
                        raw
                    ));
                }
            }
        }
    };
    *state
        .manual_android_slot
        .lock()
        .map_err(|e| e.to_string())? = normalized;
    state.notify_usb_poll();
    Ok(())
}

#[tauri::command]
fn get_pc_timezone() -> String {
    detect_pc_iana_timezone()
}

#[tauri::command]
fn scan_local_assets(
    selected_path: Option<String>,
    state: State<'_, Arc<AppState>>,
) -> LocalReleaseAssets {
    if let Some(p) = selected_path {
        let trimmed = p.trim();
        if !trimmed.is_empty() {
            return discover_local_assets(
                Some(&PathBuf::from(trimmed)),
                state.exe_dir.as_deref(),
            );
        }
    }
    auto_scan_pc_assets(&state.work_dir, state.exe_dir.as_deref())
}

#[tauri::command]
async fn query_latest_release() -> Result<LatestReleaseMeta, String> {
    fetch_latest_release().await
}

#[tauri::command]
async fn download_latest_release(
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<LocalReleaseAssets, String> {
    emit_log(&app, "INFO", "Querying latest release from GitHub...");
    emit_progress(&app, 2.0, "Fetching release metadata...", None, None);
    let rel = fetch_latest_release().await?;
    emit_log(&app, "OK", &format!("Found release: {}", rel.tag_name));

    let dl_dir = state.work_dir.join("downloads").join(&rel.tag_name);
    std::fs::create_dir_all(&dl_dir).map_err(|e| e.to_string())?;

    let wanted: Vec<_> = rel
        .assets
        .into_iter()
        .filter(|a| {
            let low = a.name.to_ascii_lowercase();
            ((low.starts_with("pipa-ubuntu-") || low.starts_with("pipa-fedora-"))
                && (low.ends_with(".zip") || low.ends_with(".tar.zst"))
                && !low.contains("installer"))
                || a.name == "pipa-installer-boot.img"
                || a.name == "PipaDualBootSwitcher.apk"
        })
        .collect();

    if wanted.is_empty() {
        return Err(format!("No matching release assets found in {}", rel.tag_name));
    }

    for asset in wanted {
        let dest = dl_dir.join(&asset.name);
        if dest.is_file()
            && asset.size > 0
            && std::fs::metadata(&dest).map(|m| m.len()).unwrap_or(0) == asset.size
        {
            emit_log(&app, "OK", &format!("Already downloaded: {}", asset.name));
            continue;
        }
        emit_log(
            &app,
            "INFO",
            &format!(
                "Downloading {} ({:.1} MiB)...",
                asset.name,
                asset.size as f64 / 1_048_576.0
            ),
        );
        let name_clone = asset.name.clone();
        download_file(&asset.url, &dest, |done, total, mbps| {
            let pct = if total > 0 {
                (done as f64 / total as f64) * 100.0
            } else {
                0.0
            };
            let eta = if mbps > 0.05 && total > done {
                Some(((total - done) as f64 / 1_048_576.0 / mbps) as u64)
            } else {
                None
            };
            emit_progress(
                &app,
                pct,
                &format!(
                    "Downloading {} ({:.1}/{:.1} MiB)",
                    name_clone,
                    done as f64 / 1_048_576.0,
                    total as f64 / 1_048_576.0
                ),
                Some(mbps),
                eta,
            );
        })
        .await?;
        emit_log(&app, "OK", &format!("Downloaded {}", asset.name));
    }

    emit_progress(&app, 100.0, &format!("Release {} ready!", rel.tag_name), None, None);
    Ok(discover_local_assets(Some(&dl_dir), state.exe_dir.as_deref()))
}

#[tauri::command]
async fn install_platform_tools(
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<(String, String), String> {
    emit_log(&app, "INFO", "Checking / downloading Google Android Platform Tools...");
    let mut runner = ToolRunner::new(state.work_dir.clone());
    let (adb, fb) = runner
        .ensure_platform_tools(|done, total, mbps| {
            let pct = if total > 0 {
                (done as f64 / total as f64) * 100.0
            } else {
                50.0
            };
            emit_progress(&app, pct, "Downloading Google Platform Tools...", Some(mbps), None);
        })
        .await?;
    if let Ok(mut tp) = state.tool_paths.lock() {
        *tp = (Some(adb.clone()), Some(fb.clone()));
    }
    state.notify_usb_poll();
    emit_log(&app, "OK", &format!("Platform Tools ready: {}", fb));
    emit_progress(&app, 100.0, "Platform Tools installed.", None, None);
    Ok((adb, fb))
}

fn connect_or_boot_sync(
    app: &AppHandle,
    state: &AppState,
    installer_boot_path: Option<&str>,
) -> Result<(String, ProbeInfo), String> {
    emit_progress(app, 10.0, "Checking for active Pipa Installer USB link...", None, None);
    for port in discover_serial_ports(false) {
        if let Ok(mut cli) = PipaAgentClient::connect(&port) {
            if let Ok(pong) = cli.ping(1) {
                emit_log(app, "OK", &format!("Installer agent active on {}: {}", port, pong));
                let info = cli.probe()?;
                *state.agent_port.lock().unwrap() = Some(port.clone());
                *state.last_probe.lock().unwrap() = Some(info.clone());
                emit_progress(app, 100.0, &format!("Probed {:.1} GiB UFS.", info.disk_gib), None, None);
                return Ok((port, info));
            }
        }
    }

    let runner = ToolRunner::new(state.work_dir.clone());
    if runner.adb.is_none() || runner.fastboot.is_none() {
        return Err("Platform Tools (adb/fastboot) not found. Click 'Install Tools' in Step 1 first.".into());
    }

    let (_android_slot, mut linux_slot, slot_source) = resolve_app_slots(state, &runner);

    if runner.fastboot_devices().is_empty() {
        if !runner.adb_devices().is_empty() {
            emit_progress(app, 25.0, "Rebooting Android tablet into Fastboot...", None, None);
            emit_log(app, "INFO", "Rebooting tablet from Android into Fastboot...");
            runner.reboot_adb_to_bootloader()?;
        } else {
            emit_progress(app, 25.0, "Waiting for Fastboot (hold Vol Down + Power)...", None, None);
        }
        runner.wait_for_fastboot(45)?;
    }

    if slot_source == "default" {
        let (_, resolved_linux, _) = resolve_app_slots(state, &runner);
        linux_slot = resolved_linux;
    }

    let boot_str = installer_boot_path
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| "pipa-installer-boot.img not selected or found in Step 1.".to_string())?;
    let boot_path = PathBuf::from(boot_str);
    if !boot_path.is_file() {
        return Err(format!("Installer boot image not found: {}", boot_str));
    }

    emit_progress(app, 50.0, "Booting RAM-only pipa-installer-boot.img...", None, None);
    runner.fastboot_boot_ram(&boot_path, &linux_slot, true, |lvl, msg| emit_log(app, lvl, msg))?;

    emit_progress(app, 75.0, "Waiting for USB serial handshake...", None, None);
    let port = runner.wait_for_agent(45)?;
    emit_log(app, "OK", &format!("Connected to installer agent on {}", port));

    let mut cli = PipaAgentClient::connect(&port)?;
    let info = cli.probe()?;
    *state.agent_port.lock().unwrap() = Some(port.clone());
    *state.last_probe.lock().unwrap() = Some(info.clone());
    emit_progress(
        app,
        100.0,
        &format!("Probed {:.1} GiB UFS ({} partitions).", info.disk_gib, info.partitions.len()),
        None,
        None,
    );
    Ok((port, info))
}

#[tauri::command]
async fn probe_tablet(
    installer_boot_path: Option<String>,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<(String, ProbeInfo), String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        connect_or_boot_sync(&app, &st, installer_boot_path.as_deref())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn run_backup(
    installer_boot_path: Option<String>,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<BackupSummary, String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let port = {
            let cur = st.agent_port.lock().unwrap().clone();
            if let Some(p) = cur.filter(|p| PipaAgentClient::connect(p).and_then(|mut c| c.ping(1)).is_ok()) {
                p
            } else {
                connect_or_boot_sync(&app, &st, installer_boot_path.as_deref())?.0
            }
        };

        let runner = ToolRunner::new(st.work_dir.clone());
        let (android_slot, _linux_slot, _) = resolve_app_slots(&st, &runner);

        let ts = Local::now().format("%Y%m%d-%H%M%S").to_string();
        let bdir = st.work_dir.join("pipa-backups").join(&ts);
        std::fs::create_dir_all(&bdir).map_err(|e| e.to_string())?;

        let mut cli = PipaAgentClient::connect(&port)?;
        let dtbo_target = format!("dtbo_{}", android_slot);
        let dtbo_file = format!("dtbo_{}.img", android_slot);
        let boot_target = format!("boot_{}", android_slot);
        let boot_file = format!("boot_{}.img", android_slot);
        let targets = [
            ("gpt_sda", "gpt_sda.bin", 0.0, 10.0),
            (dtbo_target.as_str(), dtbo_file.as_str(), 10.0, 30.0),
            (boot_target.as_str(), boot_file.as_str(), 30.0, 100.0),
        ];

        let mut results = Vec::new();
        for (target, fname, s_pct, e_pct) in targets {
            emit_log(&app, "INFO", &format!("Backing up {} -> {}...", target, fname));
            let dest = bdir.join(fname);
            let (nbytes, sha) = cli.backup(target, &dest, |done, total, mbps| {
                let frac = if total > 0 { done as f64 / total as f64 } else { 1.0 };
                let pct = s_pct + frac * (e_pct - s_pct);
                emit_progress(
                    &app,
                    pct,
                    &format!(
                        "Backing up {} ({:.1}/{:.1} MiB)",
                        fname,
                        done as f64 / 1_048_576.0,
                        total as f64 / 1_048_576.0
                    ),
                    Some(mbps),
                    None,
                );
            })?;
            emit_log(
                &app,
                "OK",
                &format!("Verified {}: {} bytes | SHA-256 {}...", fname, nbytes, &sha[..16]),
            );
            results.push(BackupFileResult {
                file_name: fname.to_string(),
                bytes: nbytes,
                sha256: sha,
            });
        }

        let manifest_path = bdir.join("manifest.json");
        let manifest_json = serde_json::to_string_pretty(&results).map_err(|e| e.to_string())?;
        std::fs::write(&manifest_path, manifest_json).map_err(|e| e.to_string())?;

        let dir_str = bdir.to_string_lossy().to_string();
        *st.last_backup_dir.lock().unwrap() = Some(dir_str.clone());
        emit_progress(&app, 100.0, &format!("All 3 backups verified in {}", dir_str), None, None);

        Ok(BackupSummary {
            dir: dir_str,
            files: results,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn preview_repartition_plan(
    fedora_gib: u64,
    include_esp: bool,
    state: State<'_, Arc<AppState>>,
) -> Result<RepartitionPlan, String> {
    let guard = state.last_probe.lock().map_err(|e| e.to_string())?;
    let probe = guard
        .as_ref()
        .ok_or_else(|| "Probe tablet in Step 2 first.".to_string())?;
    compute_repartition_plan(probe, fedora_gib, include_esp)
}

#[tauri::command]
async fn execute_repartition(
    fedora_gib: u64,
    include_esp: bool,
    confirm_token: String,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<ProbeInfo, String> {
    if confirm_token.trim() != "REPARTITION" {
        return Err("Type REPARTITION in uppercase to confirm wiping userdata.".into());
    }
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        runner.check_adb_battery_min(20)?;
        runner.verify_bootloader_unlocked()?;

        let port = st
            .agent_port
            .lock()
            .unwrap()
            .clone()
            .ok_or_else(|| "Connect & probe tablet in Step 2 first.".to_string())?;

        emit_progress(&app, 25.0, "Running exact 1 MiB-aligned sgdisk repartition...", None, None);
        let mut cli = PipaAgentClient::connect(&port)?;
        let res = cli.repartition(fedora_gib, include_esp, "PIPA_WIPE_USERDATA")?;
        emit_log(&app, "OK", &format!("Repartition succeeded: {}", res));

        let new_probe = cli.probe()?;
        *st.last_probe.lock().unwrap() = Some(new_probe.clone());
        emit_progress(
            &app,
            100.0,
            "Repartition complete! Boot Mi Recovery -> Wipe Data -> Wipe All Data to format Android userdata.",
            None,
            None,
        );
        Ok(new_probe)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn validate_firstboot_config(cfg: FirstBootConfig) -> Result<String, String> {
    build_firstboot_env(&cfg)
}

#[tauri::command]
async fn provision_existing_linux(
    installer_boot_path: Option<String>,
    cfg: FirstBootConfig,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    let env_text = build_firstboot_env(&cfg)?;
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let (port, info) = connect_or_boot_sync(&app, &st, installer_boot_path.as_deref())?;
        if !info.has_linux {
            return Err("No 'linux' partition found on UFS storage. Repartition and flash Ubuntu first.".into());
        }

        let runner = ToolRunner::new(st.work_dir.clone());
        let (_android_slot, linux_slot, _) = resolve_app_slots(&st, &runner);
        let linux_upper = linux_slot.to_ascii_uppercase();

        emit_progress(
            &app,
            45.0,
            "Writing /etc/pipa-firstboot.env onto existing Ubuntu partition...",
            None,
            None,
        );
        emit_log(
            &app,
            "INFO",
            &format!("Provisioning existing {} ({}) without wiping OS data...", info.linux_dev, cfg.username),
        );

        let mut cli = PipaAgentClient::connect(&port)?;
        let res = cli.provision(&env_text)?;
        emit_log(&app, "OK", &format!("Provisioned /etc/pipa-firstboot.env ({})", res));

        emit_progress(
            &app,
            78.0,
            &format!("Rebooting into Fastboot to launch Ubuntu on Slot {}...", linux_upper),
            None,
            None,
        );
        let _ = cli.reboot("bootloader");
        *st.agent_port.lock().unwrap() = None;

        runner.wait_for_fastboot(45)?;
        runner.verify_pipa_fastboot()?;
        runner.fastboot_set_active(&linux_slot)?;
        runner.fastboot_reboot()?;
        emit_progress(
            &app,
            100.0,
            "Done! Tablet is booting Ubuntu to apply account & Wi-Fi settings.",
            None,
            None,
        );
        Ok(format!("Provisioned {}@{}; booting Ubuntu (Slot {}).", cfg.username, cfg.hostname, linux_upper))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn flash_and_provision(
    assets: LocalReleaseAssets,
    cfg: FirstBootConfig,
    dry_run: bool,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<(), String> {
    let env_text = build_firstboot_env(&cfg)?;

    if dry_run {
        let runner = ToolRunner::new(state.work_dir.clone());
        let (android_slot, linux_slot, _) = resolve_app_slots(&state, &runner);
        emit_log(&app, "INFO", "[DRY-RUN] Validated /etc/pipa-firstboot.env:");
        for line in env_text.lines() {
            let safe = if line.starts_with("PIPA_PASSWORD=")
                || line.starts_with("PIPA_ROOT_PASSWORD=")
                || line.starts_with("PIPA_WIFI_PASS=")
            {
                let k = line.split('=').next().unwrap_or("");
                format!("{}='***'", k)
            } else {
                line.to_string()
            };
            emit_log(&app, "INFO", &format!("  {}", safe));
        }
        emit_log(
            &app,
            "INFO",
            &format!(
                "[DRY-RUN] Plan: fastboot verify pipa -> flash boot_{} -> flash linux -> erase dtbo_{} -> provision -> set_active {} -> reboot (Android on Slot {} untouched)",
                linux_slot,
                linux_slot,
                linux_slot,
                android_slot.to_ascii_uppercase()
            ),
        );
        emit_progress(&app, 100.0, "Dry-run validation complete (zero writes made).", None, None);
        return Ok(());
    }

    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        if runner.adb.is_none() || runner.fastboot.is_none() {
            return Err("Platform Tools missing. Install in Step 1 first.".into());
        }
        runner.check_adb_battery_min(20)?;

        let (mut android_slot, mut linux_slot, slot_source) = resolve_app_slots(&st, &runner);

        emit_progress(&app, 5.0, "Extracting boot.img & root.img...", None, None);
        let extract_dir = st.work_dir.join("extracted");
        let (boot_img, root_img) = extract_fedora_images(&assets, &extract_dir, |name, done, total| {
            let pct = 5.0 + (done as f64 / total.max(1) as f64) * 18.0;
            emit_progress(
                &app,
                pct,
                &format!(
                    "Extracting {} ({:.1}/{:.1} MiB)...",
                    name,
                    done as f64 / 1_048_576.0,
                    total as f64 / 1_048_576.0
                ),
                None,
                None,
            );
        })?;
        emit_log(&app, "OK", &format!("Images ready: {} & {}", boot_img.display(), root_img.display()));

        // Reboot out of RAM installer or Android into Fastboot
        let cur_port = st.agent_port.lock().unwrap().clone();
        if let Some(p) = cur_port {
            if let Ok(mut cli) = PipaAgentClient::connect(&p) {
                let _ = cli.reboot("bootloader");
            }
            *st.agent_port.lock().unwrap() = None;
        }
        if runner.fastboot_devices().is_empty() && !runner.adb_devices().is_empty() {
            runner.reboot_adb_to_bootloader()?;
        }
        emit_progress(&app, 26.0, "Waiting for Fastboot...", None, None);
        runner.wait_for_fastboot(45)?;
        runner.verify_pipa_fastboot()?;
        runner.verify_bootloader_unlocked()?;

        if slot_source == "default" {
            let (resolved_android, resolved_linux, _) = resolve_app_slots(&st, &runner);
            android_slot = resolved_android;
            linux_slot = resolved_linux;
        }

        if linux_slot == android_slot {
            return Err(format!(
                "SAFETY ABORT: Resolved Linux target slot '{}' equals Android slot '{}'.",
                linux_slot, android_slot
            ));
        }

        const FASTBOOT_SAFE_MAX_BYTES: u64 = 4_000_000_000;
        let root_bytes = std::fs::metadata(&root_img)
            .map_err(|e| format!("Failed reading root.img metadata: {}", e))?
            .len();
        let needs_serial_flash = root_bytes >= FASTBOOT_SAFE_MAX_BYTES;
        let installer_boot_path = assets
            .installer_boot_img
            .as_ref()
            .map(|ib| PathBuf::from(&ib.path))
            .filter(|p| p.is_file());

        if needs_serial_flash && installer_boot_path.is_none() {
            return Err(format!(
                "root.img is {:.2} GiB (>= 4 GiB Xiaomi Pad 6 ABL Fastboot wraparound limit). A valid pipa-installer-boot.img with CAPS=FLASH64 is required to stream linux safely over 64-bit USB serial.",
                root_bytes as f64 / 1_073_741_824.0
            ));
        }

        let boot_part = format!("boot_{}", linux_slot);
        let dtbo_part = format!("dtbo_{}", linux_slot);
        let linux_upper = linux_slot.to_ascii_uppercase();

        emit_progress(&app, 32.0, &format!("Flashing {}...", boot_part), None, None);
        emit_log(&app, "INFO", &format!("Flashing {}...", boot_part));
        runner.fastboot_flash(&boot_part, &boot_img)?;
        emit_log(&app, "OK", &format!("Flashed {}.", boot_part));

        emit_progress(&app, 38.0, &format!("Clearing {}...", dtbo_part), None, None);
        runner.fastboot_erase(&dtbo_part)?;
        emit_log(&app, "OK", &format!("Erased {}.", dtbo_part));

        if needs_serial_flash {
            let ibp = installer_boot_path.unwrap();
            let gib = root_bytes as f64 / 1_073_741_824.0;
            emit_log(
                &app,
                "INFO",
                &format!(
                    "root.img is {:.2} GiB (>= 4 GiB ABL wraparound limit); using 64-bit USB serial FLASH_LINUX instead of fastboot flash.",
                    gib
                ),
            );
            emit_progress(
                &app,
                42.0,
                "Booting installer RAM image for 64-bit USB serial flash...",
                None,
                None,
            );
            runner.fastboot_boot_ram(&ibp, &linux_slot, false, |lvl, msg| {
                emit_log(&app, lvl, msg)
            })?;
            let port = runner.wait_for_agent(45)?;
            let mut cli = PipaAgentClient::connect(&port)?;
            let pong = cli.ping(3)?;
            if !pong.contains("CAPS=FLASH64") {
                return Err(format!(
                    "Loaded pipa-installer-boot.img ({}) lacks CAPS=FLASH64 support, and root.img ({:.2} GiB) exceeds Xiaomi Pad 6 ABL's 4 GiB Fastboot wraparound limit. Refusing unsafe Fastboot fallback — build or download an updated pipa-installer-boot.img with CAPS=FLASH64.",
                    pong, gib
                ));
            }
            emit_log(
                &app,
                "INFO",
                &format!(
                    "Streaming linux (root.img, {:.2} GiB) over CRC32-verified 64-bit USB serial...",
                    gib
                ),
            );
            let mut last_emit = std::time::Instant::now() - std::time::Duration::from_secs(1);
            let flash_res = cli.flash_linux(&root_img, |done, total, mbps| {
                if last_emit.elapsed().as_millis() >= 250 || done >= total {
                    last_emit = std::time::Instant::now();
                    let frac = done as f64 / total.max(1) as f64;
                    let pct = 46.0 + frac * 38.0;
                    let rem_bytes = total.saturating_sub(done) as f64;
                    let eta = if mbps > 0.05 {
                        Some((rem_bytes / (mbps * 1_048_576.0)).ceil() as u64)
                    } else {
                        None
                    };
                    emit_progress(
                        &app,
                        pct,
                        &format!(
                            "Flashing linux via 64-bit USB serial ({:.2}/{:.2} GiB)...",
                            done as f64 / 1_073_741_824.0,
                            total as f64 / 1_073_741_824.0
                        ),
                        Some(mbps),
                        eta,
                    );
                }
            })?;
            emit_log(
                &app,
                "OK",
                &format!("64-bit USB serial flash complete: {}", flash_res),
            );

            emit_progress(
                &app,
                86.0,
                "Provisioning account & Wi-Fi (/etc/pipa-firstboot.env)...",
                None,
                None,
            );
            let res = cli.provision(&env_text)?;
            emit_log(
                &app,
                "OK",
                &format!("Provisioned /etc/pipa-firstboot.env ({})", res),
            );
            let _ = cli.reboot("bootloader");
            emit_progress(
                &app,
                93.0,
                &format!("Returning to Fastboot to activate Slot {}...", linux_upper),
                None,
                None,
            );
            runner.wait_for_fastboot(45)?;
        } else {
            emit_progress(&app, 48.0, "Flashing linux (root.img — 2-4 min)...", None, None);
            emit_log(&app, "INFO", "Flashing linux (root.img)...");
            runner.fastboot_flash("linux", &root_img)?;
            emit_log(&app, "OK", "Flashed linux.");

            if let Some(ibp) = installer_boot_path {
                emit_progress(
                    &app,
                    82.0,
                    "Booting installer RAM image to provision account & Wi-Fi...",
                    None,
                    None,
                );
                runner.fastboot_boot_ram(&ibp, &linux_slot, false, |lvl, msg| {
                    emit_log(&app, lvl, msg)
                })?;
                let port = runner.wait_for_agent(45)?;
                let mut cli = PipaAgentClient::connect(&port)?;
                let res = cli.provision(&env_text)?;
                emit_log(
                    &app,
                    "OK",
                    &format!("Provisioned /etc/pipa-firstboot.env ({})", res),
                );
                let _ = cli.reboot("bootloader");
                emit_progress(
                    &app,
                    93.0,
                    &format!("Returning to Fastboot to activate Slot {}...", linux_upper),
                    None,
                    None,
                );
                runner.wait_for_fastboot(45)?;
            }
        }

        emit_progress(
            &app,
            97.0,
            &format!("Setting Active Slot {} & booting Ubuntu 26.04...", linux_upper),
            None,
            None,
        );
        runner.fastboot_set_active(&linux_slot)?;
        runner.fastboot_reboot()?;
        emit_progress(&app, 100.0, "Done! Xiaomi Pad 6 is booting Ubuntu 26.04.", None, None);
        emit_log(&app, "OK", "All done! Welcome to Ubuntu 26.04 on Xiaomi Pad 6.");
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn restore_android_slot_a(
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        emit_progress(&app, 12.0, "Checking tablet mode & current slot...", None, None);

        let (mut android_slot, _, slot_source) = resolve_app_slots(&st, &runner);

        if runner.fastboot_devices().is_empty()
            && discover_serial_ports(false).is_empty()
            && !runner.adb_devices().is_empty()
        {
            if let Some(cur_slot) = runner.adb_slot_suffix() {
                *st.detected_android_slot.lock().unwrap() = Some(cur_slot.clone());
                let cur_upper = cur_slot.to_ascii_uppercase();
                emit_log(
                    &app,
                    "OK",
                    &format!("Tablet is already booted on Android (Slot {}).", cur_upper),
                );
                emit_progress(
                    &app,
                    100.0,
                    &format!("Already on Android (Slot {}).", cur_upper),
                    None,
                    None,
                );
                return Ok(format!("Already on Android (Slot {}).", cur_upper));
            }
        }

        let ports = discover_serial_ports(false);
        for p in ports {
            if crate::serial::probe_installer_ping(&p) {
                if let Ok(mut cli) = PipaAgentClient::connect(&p) {
                    emit_progress(
                        &app,
                        32.0,
                        &format!("Rebooting installer ({}) to Fastboot...", p),
                        None,
                        None,
                    );
                    let _ = cli.reboot("bootloader");
                    *st.agent_port.lock().unwrap() = None;
                    break;
                }
            }
        }

        if runner.fastboot_devices().is_empty() && !runner.adb_devices().is_empty() {
            emit_progress(&app, 35.0, "Rebooting Android into Fastboot...", None, None);
            runner.reboot_adb_to_bootloader()?;
        }

        emit_progress(&app, 58.0, "Waiting for Fastboot...", None, None);
        runner.wait_for_fastboot(45)?;
        runner.verify_pipa_fastboot()?;
        if slot_source == "default" {
            let (resolved_android, _, _) = resolve_app_slots(&st, &runner);
            android_slot = resolved_android;
        }
        let android_upper = android_slot.to_ascii_uppercase();
        emit_progress(&app, 82.0, &format!("Setting active slot to {}...", android_upper), None, None);
        runner.fastboot_set_active(&android_slot)?;
        emit_progress(
            &app,
            95.0,
            &format!("Rebooting into HyperOS Android (Slot {})...", android_upper),
            None,
            None,
        );
        runner.fastboot_reboot()?;
        emit_log(
            &app,
            "OK",
            &format!("Switched active slot to {} and rebooting into Android.", android_upper),
        );
        emit_progress(&app, 100.0, &format!("Switched to Android (Slot {}).", android_upper), None, None);
        Ok(format!("Switched to Android (Slot {}).", android_upper))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn reboot_to_recovery(
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        emit_progress(&app, 15.0, "Preparing to boot Mi Recovery...", None, None);

        let (mut android_slot, _, slot_source) = resolve_app_slots(&st, &runner);

        if runner.fastboot_devices().is_empty() && !runner.adb_devices().is_empty() {
            emit_log(&app, "INFO", "Rebooting Android ADB tablet into Mi Recovery...");
            emit_progress(&app, 70.0, "Rebooting into Mi Recovery...", None, None);
            runner.reboot_adb_to_recovery()?;
            emit_progress(&app, 100.0, "Tablet rebooting into Mi Recovery.", None, None);
            return Ok(
                "Rebooting into Mi Recovery via ADB. Choose 'Wipe Data -> Wipe All Data' if Android needs userdata formatted."
                    .into(),
            );
        }

        if runner.fastboot_devices().is_empty() {
            for p in discover_serial_ports(false) {
                if crate::serial::probe_installer_ping(&p) {
                    if let Ok(mut cli) = PipaAgentClient::connect(&p) {
                        emit_progress(
                            &app,
                            30.0,
                            &format!("Rebooting installer ({}) to Fastboot...", p),
                            None,
                            None,
                        );
                        let _ = cli.reboot("bootloader");
                        *st.agent_port.lock().unwrap() = None;
                        break;
                    }
                }
            }
        }

        emit_progress(&app, 45.0, "Waiting for Fastboot...", None, None);
        runner.wait_for_fastboot(45)?;
        runner.verify_pipa_fastboot()?;
        if slot_source == "default" {
            let (resolved_android, _, _) = resolve_app_slots(&st, &runner);
            android_slot = resolved_android;
        }
        let android_upper = android_slot.to_ascii_uppercase();
        emit_progress(
            &app,
            75.0,
            &format!("Activating Android Slot {} & booting Mi Recovery...", android_upper),
            None,
            None,
        );
        runner.fastboot_set_active(&android_slot)?;
        runner.fastboot_reboot_recovery()?;
        emit_log(
            &app,
            "OK",
            &format!(
                "Switched active slot to {} and rebooting into Mi Recovery.",
                android_upper
            ),
        );
        emit_progress(
            &app,
            100.0,
            &format!("Booting Mi Recovery (Slot {})...", android_upper),
            None,
            None,
        );
        Ok(format!(
            "Switched active slot to {} and rebooted into Mi Recovery. Choose 'Wipe Data -> Wipe All Data' so HyperOS formats userdata cleanly.",
            android_upper
        ))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn fix_brightness_adb(
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<(), String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        emit_log(&app, "INFO", "Sending 3s display Sleep/Wake reset over ADB...");
        emit_progress(&app, 35.0, "Resetting HyperOS DSI panel registers...", None, None);
        runner.fix_hyperos_brightness()?;
        emit_log(&app, "OK", "HyperOS panel brightness reset complete.");
        emit_progress(&app, 100.0, "Panel brightness reset complete.", None, None);
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn install_dualboot_apk(
    apk_path: String,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<(), String> {
    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        if runner.adb_devices().is_empty() {
            return Err("No Android device detected via ADB. Boot Android with USB Debugging enabled.".into());
        }
        let p = PathBuf::from(&apk_path);
        emit_log(&app, "INFO", &format!("Installing {} via ADB...", p.file_name().unwrap_or_default().to_string_lossy()));
        emit_progress(&app, 45.0, "Installing PipaDualBootSwitcher.apk...", None, None);
        runner.adb_install_apk(&p)?;
        emit_log(&app, "OK", "Installed PipaDualBootSwitcher.apk cleanly!");
        emit_progress(&app, 100.0, "DualBoot APK installed.", None, None);
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

fn ensure_fastboot_mode(
    app: &AppHandle,
    state: &AppState,
    runner: &ToolRunner,
    wait_secs: u64,
) -> Result<(), String> {
    if runner.fastboot.is_none() {
        return Err("Platform Tools (fastboot) not found. Install in Step 1 first.".into());
    }

    if runner.fastboot_devices().is_empty() {
        for port in discover_serial_ports(false) {
            if crate::serial::probe_installer_ping(&port) {
                if let Ok(mut cli) = PipaAgentClient::connect(&port) {
                    emit_progress(
                        app,
                        20.0,
                        &format!("Rebooting installer ({}) to Fastboot...", port),
                        None,
                        None,
                    );
                    emit_log(
                        app,
                        "INFO",
                        &format!("Rebooting installer agent ({}) into Fastboot...", port),
                    );
                    let _ = cli.reboot("bootloader");
                    *state.agent_port.lock().unwrap() = None;
                    break;
                }
            }
        }
    }

    if runner.fastboot_devices().is_empty() && !runner.adb_devices().is_empty() {
        emit_progress(app, 25.0, "Rebooting Android tablet into Fastboot...", None, None);
        emit_log(app, "INFO", "Rebooting tablet from Android into Fastboot...");
        runner.reboot_adb_to_bootloader()?;
    } else if runner.fastboot_devices().is_empty() {
        emit_progress(
            app,
            25.0,
            "Waiting for Fastboot (hold Vol Down + Power)...",
            None,
            None,
        );
    }

    runner.wait_for_fastboot(wait_secs)?;
    Ok(())
}

#[tauri::command]
async fn sha256_file(path: String, app: AppHandle) -> Result<BackupFileResult, String> {
    tokio::task::spawn_blocking(move || {
        let p = PathBuf::from(path.trim());
        let file_name = p
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| path.clone());
        emit_log(&app, "INFO", &format!("Computing SHA-256 for {}...", file_name));
        emit_progress(&app, 15.0, &format!("Hashing {}...", file_name), None, None);
        let (bytes, sha256) = compute_file_sha256(&p)?;
        emit_log(
            &app,
            "OK",
            &format!("SHA-256 {}: {} bytes | {}", file_name, bytes, sha256),
        );
        emit_progress(&app, 100.0, &format!("Verified SHA-256 for {}", file_name), None, None);
        Ok(BackupFileResult {
            file_name,
            bytes,
            sha256,
        })
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn ram_boot_uboot(
    u_boot_path: String,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    let p = PathBuf::from(u_boot_path.trim());
    if !p.is_file() {
        return Err(format!("U-Boot image not found: {}", u_boot_path));
    }

    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        let (_, mut linux_slot, slot_source) = resolve_app_slots(&st, &runner);
        ensure_fastboot_mode(&app, &st, &runner, 45)?;
        runner.verify_pipa_fastboot()?;
        runner.verify_bootloader_unlocked()?;

        if slot_source == "default" {
            let (_, resolved_linux, _) = resolve_app_slots(&st, &runner);
            linux_slot = resolved_linux;
        }

        let fname = p
            .file_name()
            .map(|n| n.to_string_lossy().to_string())
            .unwrap_or_else(|| "u-boot.img".into());
        emit_progress(
            &app,
            65.0,
            &format!("RAM-booting {} (zero writes)...", fname),
            None,
            None,
        );
        runner.fastboot_boot_ram(&p, &linux_slot, false, |lvl, msg| emit_log(&app, lvl, msg))?;
        emit_log(&app, "OK", &format!("RAM-booted {} cleanly.", fname));
        emit_progress(&app, 100.0, &format!("RAM-booted {}.", fname), None, None);
        Ok(format!("RAM-booted {} cleanly.", fname))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn restore_stock_boot_backup(
    backup_dir: String,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    let bdir = PathBuf::from(backup_dir.trim());
    if !bdir.is_dir() {
        return Err(format!("Backup directory not found: {}", backup_dir));
    }

    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        let (android_slot, _, _) = resolve_app_slots(&st, &runner);

        let (target_slot, boot_img, dtbo_img) = {
            let candidates = [android_slot.as_str(), "a", "b"];
            let mut found = None;
            for cand in candidates {
                let b = bdir.join(format!("boot_{}.img", cand));
                let d = bdir.join(format!("dtbo_{}.img", cand));
                if b.is_file() && d.is_file() {
                    found = Some((cand.to_string(), b, d));
                    break;
                }
            }
            found.ok_or_else(|| {
                format!(
                    "Missing matching boot_<slot>.img & dtbo_<slot>.img (checked boot_{0}.img/dtbo_{0}.img, boot_a.img/dtbo_a.img, boot_b.img/dtbo_b.img) in {1}",
                    android_slot,
                    bdir.display()
                )
            })?
        };

        ensure_fastboot_mode(&app, &st, &runner, 45)?;
        runner.verify_pipa_fastboot()?;
        runner.verify_bootloader_unlocked()?;

        let boot_part = format!("boot_{}", target_slot);
        let dtbo_part = format!("dtbo_{}", target_slot);
        let target_upper = target_slot.to_ascii_uppercase();

        emit_progress(&app, 50.0, &format!("Flashing {} from backup...", boot_part), None, None);
        emit_log(&app, "INFO", &format!("Flashing {} ({})...", boot_part, boot_img.display()));
        runner.fastboot_flash(&boot_part, &boot_img)?;
        emit_log(&app, "OK", &format!("Restored {}.", boot_part));

        emit_progress(&app, 75.0, &format!("Flashing {} from backup...", dtbo_part), None, None);
        emit_log(&app, "INFO", &format!("Flashing {} ({})...", dtbo_part, dtbo_img.display()));
        runner.fastboot_flash(&dtbo_part, &dtbo_img)?;
        emit_log(&app, "OK", &format!("Restored {}.", dtbo_part));

        emit_progress(
            &app,
            92.0,
            &format!("Setting active slot {} & rebooting...", target_upper),
            None,
            None,
        );
        runner.fastboot_set_active(&target_slot)?;
        runner.fastboot_reboot()?;
        emit_log(
            &app,
            "OK",
            &format!(
                "Restored stock {} + {} and rebooting into Slot {}.",
                boot_part, dtbo_part, target_upper
            ),
        );
        emit_progress(
            &app,
            100.0,
            &format!("Restored stock {} & {} (Slot {}).", boot_part, dtbo_part, target_upper),
            None,
            None,
        );
        Ok(format!(
            "Restored stock {} and {}, set active slot {}, and rebooting.",
            boot_part, dtbo_part, target_upper
        ))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn remove_dualboot_reclaim_storage(
    installer_boot_path: Option<String>,
    confirm_token: String,
    app: AppHandle,
    state: State<'_, Arc<AppState>>,
) -> Result<String, String> {
    if confirm_token.trim() != "REMOVE_DUALBOOT" {
        return Err(
            "Type REMOVE_DUALBOOT in uppercase to confirm removing Ubuntu partitions and wiping userdata."
                .into(),
        );
    }

    let st = state.inner().clone();
    tokio::task::spawn_blocking(move || {
        let _guard = ActionGuard::acquire(&st);
        let runner = ToolRunner::new(st.work_dir.clone());
        if runner.fastboot.is_none() {
            return Err("Platform Tools (fastboot) not found. Install in Step 1 first.".into());
        }

        let (mut android_slot, mut linux_slot, slot_source) = resolve_app_slots(&st, &runner);

        let mut agent_port: Option<String> = None;
        if let Some(cur) = st.agent_port.lock().unwrap().clone() {
            if PipaAgentClient::connect(&cur)
                .and_then(|mut c| c.ping(1))
                .is_ok()
            {
                agent_port = Some(cur);
            }
        }
        if agent_port.is_none() {
            for port in discover_serial_ports(false) {
                if PipaAgentClient::connect(&port)
                    .and_then(|mut c| c.ping(1))
                    .is_ok()
                {
                    agent_port = Some(port);
                    break;
                }
            }
        }

        if agent_port.is_none() {
            runner.check_adb_battery_min(20)?;
            if runner.fastboot_devices().is_empty() {
                if !runner.adb_devices().is_empty() {
                    emit_progress(
                        &app,
                        15.0,
                        "Rebooting Android tablet into Fastboot...",
                        None,
                        None,
                    );
                    emit_log(&app, "INFO", "Rebooting tablet from Android into Fastboot...");
                    runner.reboot_adb_to_bootloader()?;
                } else {
                    emit_progress(
                        &app,
                        15.0,
                        "Waiting for Fastboot (hold Vol Down + Power)...",
                        None,
                        None,
                    );
                }
                runner.wait_for_fastboot(45)?;
            }

            runner.verify_pipa_fastboot()?;
            runner.verify_bootloader_unlocked()?;

            if slot_source == "default" {
                let (resolved_android, resolved_linux, _) = resolve_app_slots(&st, &runner);
                android_slot = resolved_android;
                linux_slot = resolved_linux;
            }

            let boot_str = installer_boot_path
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .ok_or_else(|| {
                    "pipa-installer-boot.img not selected or found in Step 1.".to_string()
                })?;
            let boot_path = PathBuf::from(boot_str);
            if !boot_path.is_file() {
                return Err(format!("Installer boot image not found: {}", boot_str));
            }

            emit_progress(
                &app,
                35.0,
                "Booting RAM-only pipa-installer-boot.img...",
                None,
                None,
            );
            runner.fastboot_boot_ram(&boot_path, &linux_slot, true, |lvl, msg| {
                emit_log(&app, lvl, msg)
            })?;
            emit_progress(&app, 50.0, "Waiting for USB serial handshake...", None, None);
            agent_port = Some(runner.wait_for_agent(45)?);
        }

        let port = agent_port.unwrap();
        *st.agent_port.lock().unwrap() = Some(port.clone());

        emit_progress(
            &app,
            65.0,
            "Restoring stock GPT layout (removing esp/linux, expanding userdata)...",
            None,
            None,
        );
        emit_log(&app, "INFO", "Reclaiming stock GPT layout via installer agent...");
        let mut cli = PipaAgentClient::connect(&port)?;
        let res = cli.reclaim_stock_layout("PIPA_RESTORE_STOCK")?;
        emit_log(&app, "OK", &format!("Stock layout restored: {}", res));

        emit_progress(&app, 80.0, "Rebooting installer to Fastboot...", None, None);
        let _ = cli.reboot("bootloader");
        *st.agent_port.lock().unwrap() = None;
        *st.last_probe.lock().unwrap() = None;

        runner.wait_for_fastboot(45)?;
        runner.verify_pipa_fastboot()?;
        let android_upper = android_slot.to_ascii_uppercase();
        emit_progress(
            &app,
            92.0,
            &format!("Setting active slot {} & rebooting...", android_upper),
            None,
            None,
        );
        runner.fastboot_set_active(&android_slot)?;
        runner.fastboot_reboot()?;
        emit_log(
            &app,
            "OK",
            &format!(
                "Dual-boot removed, stock layout restored, rebooting into Android (Slot {}).",
                android_upper
            ),
        );
        emit_progress(
            &app,
            100.0,
            "Stock layout restored! Boot Android once to format userdata.",
            None,
            None,
        );
        Ok(res)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let state = Arc::new(AppState::new());
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let st_watch = app.state::<Arc<AppState>>().inner().clone();
            spawn_usb_watchers(app.handle().clone(), st_watch);

            #[cfg(windows)]
            if let Some(win) = app.get_webview_window("main") {
                if let Ok(hwnd) = win.hwnd() {
                    use windows_sys::Win32::Graphics::Dwm::{
                        DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_CAPTION_COLOR,
                        DWMWA_TEXT_COLOR, DWMWA_USE_IMMERSIVE_DARK_MODE,
                    };
                    let dark: i32 = 1;
                    let caption_color: u32 = 0x0014_100E; // #0E1014 (0x00BBGGRR)
                    let text_color: u32 = 0x00F6_F4F3;    // #F3F4F6
                    let border_color: u32 = 0x002C_231F;  // #1F232C
                    unsafe {
                        let h = hwnd.0 as _;
                        let _ = DwmSetWindowAttribute(
                            h,
                            DWMWA_USE_IMMERSIVE_DARK_MODE as u32,
                            &dark as *const i32 as _,
                            std::mem::size_of::<i32>() as u32,
                        );
                        let _ = DwmSetWindowAttribute(
                            h,
                            DWMWA_CAPTION_COLOR as u32,
                            &caption_color as *const u32 as _,
                            std::mem::size_of::<u32>() as u32,
                        );
                        let _ = DwmSetWindowAttribute(
                            h,
                            DWMWA_TEXT_COLOR as u32,
                            &text_color as *const u32 as _,
                            std::mem::size_of::<u32>() as u32,
                        );
                        let _ = DwmSetWindowAttribute(
                            h,
                            DWMWA_BORDER_COLOR as u32,
                            &border_color as *const u32 as _,
                            std::mem::size_of::<u32>() as u32,
                        );
                    }
                }
            }
            Ok(())
        })
        .manage(state)
        .invoke_handler(tauri::generate_handler![
            get_device_snapshot,
            set_android_slot_override,
            get_pc_timezone,
            scan_local_assets,
            query_latest_release,
            download_latest_release,
            install_platform_tools,
            probe_tablet,
            run_backup,
            preview_repartition_plan,
            execute_repartition,
            validate_firstboot_config,
            provision_existing_linux,
            flash_and_provision,
            restore_android_slot_a,
            reboot_to_recovery,
            fix_brightness_adb,
            install_dualboot_apk,
            sha256_file,
            ram_boot_uboot,
            restore_stock_boot_backup,
            remove_dualboot_reclaim_storage,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Pipa Dual-Boot Studio");
}
