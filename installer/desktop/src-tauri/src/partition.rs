use crate::models::{
    FirstBootConfig, PartitionEntry, ProbeInfo, RepartitionPlan, ALIGN_BYTES, ESP_MIB,
    MIN_ANDROID_GIB, MIN_FEDORA_GIB, TAIL_MARGIN_MIB,
};
use regex::Regex;
use std::collections::HashMap;

pub fn is_pipa_identifier(val: &str) -> bool {
    let v = val.trim().to_ascii_lowercase();
    v == "pipa" || v.starts_with("pipa_")
}

pub fn assert_product_is_pipa(product_str: &str) -> Result<(), String> {
    if !is_pipa_identifier(product_str) {
        return Err(format!(
            "SAFETY ABORT: Connected device reports product='{}', expected 'pipa' (Xiaomi Pad 6). Refusing to touch a different device!",
            product_str
        ));
    }
    Ok(())
}

pub fn parse_probe_lines(lines: &[String]) -> ProbeInfo {
    let mut kv: HashMap<String, String> = HashMap::new();
    let mut parts: Vec<PartitionEntry> = Vec::new();

    for raw in lines {
        let line = raw.trim();
        if line.is_empty() || line == "BEGIN" || line == "END" {
            continue;
        }
        if let Some(body) = line.strip_prefix("PART=") {
            let fields: Vec<&str> = body.split(':').collect();
            if fields.len() >= 5 {
                let start_512 = fields[2].parse::<u64>().unwrap_or(0);
                let size_512 = fields[3].parse::<u64>().unwrap_or(0);
                parts.push(PartitionEntry {
                    number: fields[0].parse::<u32>().unwrap_or(0),
                    name: fields[1].to_string(),
                    start_512,
                    size_512,
                    dev: fields[4].to_string(),
                    size_gib: (size_512 as f64 * 512.0) / 1_073_741_824.0,
                });
            }
        } else if let Some((k, v)) = line.split_once('=') {
            kv.insert(k.trim().to_string(), v.trim().to_string());
        }
    }

    parts.sort_by_key(|p| p.number);

    let disk_bytes = kv
        .get("DISK_BYTES")
        .and_then(|s| s.parse::<u64>().ok())
        .unwrap_or(0);
    let linux_dev = kv.get("LINUX_DEV").cloned().unwrap_or_default();
    let has_linux = !linux_dev.is_empty() || parts.iter().any(|p| p.name == "linux");

    let dtbo_a_state = kv
        .get("DTBO_A_STATE")
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "unknown".to_string());
    let dtbo_b_state = kv
        .get("DTBO_B_STATE")
        .map(|s| s.trim().to_ascii_lowercase())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "unknown".to_string());

    ProbeInfo {
        version: kv.get("VERSION").and_then(|s| s.parse().ok()).unwrap_or(1),
        disk: kv
            .get("DISK")
            .cloned()
            .unwrap_or_else(|| "/dev/sda".to_string()),
        disk_bytes,
        disk_gib: disk_bytes as f64 / 1_073_741_824.0,
        sector_bytes: kv
            .get("SECTOR_BYTES")
            .and_then(|s| s.parse().ok())
            .unwrap_or(4096),
        total_sectors: kv
            .get("TOTAL_SECTORS")
            .and_then(|s| s.parse().ok())
            .unwrap_or(0),
        sgdisk_verify: kv
            .get("SGDISK_VERIFY")
            .cloned()
            .unwrap_or_else(|| "UNKNOWN".to_string()),
        boot_a_dev: kv.get("BOOT_A_DEV").cloned().unwrap_or_default(),
        dtbo_a_dev: kv.get("DTBO_A_DEV").cloned().unwrap_or_default(),
        boot_b_dev: kv.get("BOOT_B_DEV").cloned().unwrap_or_default(),
        dtbo_b_dev: kv.get("DTBO_B_DEV").cloned().unwrap_or_default(),
        userdata_dev: kv.get("USERDATA_DEV").cloned().unwrap_or_default(),
        linux_dev,
        esp_dev: kv.get("ESP_DEV").cloned().unwrap_or_default(),
        has_linux,
        dtbo_a_state,
        dtbo_b_state,
        partitions: parts,
    }
}

fn normalize_slot(slot: Option<&str>) -> Option<String> {
    let s = slot?.trim().trim_start_matches('_').to_ascii_lowercase();
    match s.as_str() {
        "a" | "b" => Some(s),
        _ => None,
    }
}

pub fn opposite_slot(slot: &str) -> String {
    if slot.trim().trim_start_matches('_').eq_ignore_ascii_case("b") {
        "a".into()
    } else {
        "b".into()
    }
}

pub fn resolve_slots_from_signals(
    adb_slot: Option<&str>,
    probe: Option<&ProbeInfo>,
    fb_slot: Option<&str>,
    override_android_slot: Option<&str>,
) -> (String, String, String) {
    if let Some(s) = normalize_slot(override_android_slot) {
        let opp = opposite_slot(&s);
        return (s, opp, "manual".into());
    }
    if let Some(s) = normalize_slot(adb_slot) {
        let opp = opposite_slot(&s);
        return (s, opp, "adb".into());
    }
    if let Some(p) = probe {
        if p.has_linux {
            let a = p.dtbo_a_state.trim().to_ascii_lowercase();
            let b = p.dtbo_b_state.trim().to_ascii_lowercase();
            if a == "stock" && b == "empty" {
                return ("a".into(), "b".into(), "probe".into());
            }
            if b == "stock" && a == "empty" {
                return ("b".into(), "a".into(), "probe".into());
            }
        }
    }
    let has_linux = probe.map(|p| p.has_linux).unwrap_or(false);
    if !has_linux {
        if let Some(s) = normalize_slot(fb_slot) {
            let opp = opposite_slot(&s);
            return (s, opp, "fastboot".into());
        }
    }
    ("a".into(), "b".into(), "default".into())
}

pub fn max_fedora_gib_for_probe(probe: &ProbeInfo, include_esp: bool) -> u64 {
    let Some(ud) = probe.partitions.iter().find(|p| p.name == "userdata") else {
        return MIN_FEDORA_GIB;
    };
    if probe.sector_bytes == 0 || probe.sector_bytes % 512 != 0 {
        return MIN_FEDORA_GIB;
    }
    let mult = probe.sector_bytes / 512;
    let ud_start_lba = ud.start_512 / mult;
    let total_lba = probe.disk_bytes / probe.sector_bytes;
    let align_lba = ALIGN_BYTES / probe.sector_bytes;
    let tail_lba = TAIL_MARGIN_MIB * align_lba;
    if total_lba <= tail_lba || align_lba == 0 {
        return MIN_FEDORA_GIB;
    }
    let last_usable_lba = ((total_lba - tail_lba) / align_lba) * align_lba - 1;
    if last_usable_lba < ud_start_lba {
        return MIN_FEDORA_GIB;
    }
    let usable_lba = last_usable_lba - ud_start_lba + 1;
    let esp_lba = if include_esp { ESP_MIB * align_lba } else { 0 };
    let min_android_lba = MIN_ANDROID_GIB * 1024 * align_lba;
    if usable_lba <= esp_lba + min_android_lba {
        return MIN_FEDORA_GIB;
    }
    let avail_fedora_lba = usable_lba - esp_lba - min_android_lba;
    (avail_fedora_lba / (1024 * align_lba)).max(MIN_FEDORA_GIB)
}

pub fn compute_repartition_plan(
    probe: &ProbeInfo,
    fedora_gib: u64,
    include_esp: bool,
) -> Result<RepartitionPlan, String> {
    if fedora_gib < MIN_FEDORA_GIB {
        return Err(format!(
            "Ubuntu size must be at least {} GiB (got {}).",
            MIN_FEDORA_GIB, fedora_gib
        ));
    }
    if probe.has_linux {
        return Err("A 'linux' partition already exists on /dev/sda; skip repartitioning.".into());
    }
    let ud = probe
        .partitions
        .iter()
        .find(|p| p.name == "userdata")
        .ok_or_else(|| "Could not find 'userdata' partition on /dev/sda.".to_string())?;

    let max_num = probe.partitions.iter().map(|p| p.number).max().unwrap_or(0);
    let max_start = probe
        .partitions
        .iter()
        .map(|p| p.start_512)
        .max()
        .unwrap_or(0);
    if ud.number != max_num || ud.start_512 != max_start {
        return Err(format!(
            "'userdata' (#{}) is not the last partition on /dev/sda; aborting for safety.",
            ud.number
        ));
    }

    let sector_bytes = probe.sector_bytes;
    if sector_bytes == 0 || sector_bytes % 512 != 0 {
        return Err(format!("Unsupported logical sector size: {}", sector_bytes));
    }
    let mult = sector_bytes / 512;
    if ud.start_512 % mult != 0 {
        return Err(format!(
            "userdata start sector ({} * 512B) is not aligned to {}B sectors.",
            ud.start_512, sector_bytes
        ));
    }

    let ud_start_lba = ud.start_512 / mult;
    let total_lba = probe.disk_bytes / sector_bytes;
    let align_lba = ALIGN_BYTES / sector_bytes;
    let tail_lba = TAIL_MARGIN_MIB * align_lba;
    let last_usable_lba = ((total_lba - tail_lba) / align_lba) * align_lba - 1;

    let fedora_lba = fedora_gib * 1024 * align_lba;
    let esp_lba = if include_esp { ESP_MIB * align_lba } else { 0 };
    let min_android_lba = MIN_ANDROID_GIB * 1024 * align_lba;

    let linux_start_lba = ((last_usable_lba + 1 - fedora_lba) / align_lba) * align_lba;
    let (esp_num, esp_start_lba, esp_end_lba, ud_end_lba, linux_num) = if include_esp {
        let es = linux_start_lba - esp_lba;
        (
            Some(ud.number + 1),
            Some(es),
            Some(linux_start_lba - 1),
            es - 1,
            ud.number + 2,
        )
    } else {
        (None, None, None, linux_start_lba - 1, ud.number + 1)
    };

    let ud_sectors = ud_end_lba.saturating_sub(ud_start_lba) + 1;
    let max_fed = max_fedora_gib_for_probe(probe, include_esp);
    if ud_sectors < min_android_lba {
        return Err(format!(
            "Requested {} GiB for Ubuntu leaves less than {} GiB for Android (maximum safe Ubuntu size: {} GiB).",
            fedora_gib, MIN_ANDROID_GIB, max_fed
        ));
    }

    for p in &probe.partitions {
        if p.number < ud.number {
            let prev_end_bytes = (p.start_512 + p.size_512) * 512;
            if ud_start_lba * sector_bytes < prev_end_bytes {
                return Err(format!(
                    "Overlap detected with partition #{} ({})!",
                    p.number, p.name
                ));
            }
        }
    }

    let android_gib = (ud_sectors as f64 * sector_bytes as f64) / 1_073_741_824.0;
    let actual_fedora_gib =
        ((last_usable_lba - linux_start_lba + 1) as f64 * sector_bytes as f64) / 1_073_741_824.0;

    Ok(RepartitionPlan {
        sector_bytes,
        disk_bytes: probe.disk_bytes,
        userdata_num: ud.number,
        userdata_start_lba: ud_start_lba,
        userdata_end_lba: ud_end_lba,
        esp_num,
        esp_start_lba,
        esp_end_lba,
        linux_num,
        linux_start_lba,
        linux_end_lba: last_usable_lba,
        android_gib,
        esp_mib: if include_esp { ESP_MIB } else { 0 },
        fedora_gib: actual_fedora_gib,
        include_esp,
        requested_fedora_gib: fedora_gib,
        max_fedora_gib: max_fed,
    })
}

pub fn shell_single_quote(val: &str) -> String {
    format!("'{}'", val.replace('\'', "'\"'\"'"))
}

pub fn build_firstboot_env(cfg: &FirstBootConfig) -> Result<String, String> {
    let user_re = Regex::new(r"^[a-z_][a-z0-9_-]{0,31}$").unwrap();
    let host_re = Regex::new(r"^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$").unwrap();

    if !user_re.is_match(&cfg.username) {
        return Err("Invalid Linux username: use lowercase letters, digits, '_' or '-', starting with a letter.".into());
    }
    if cfg.password.is_empty() {
        return Err("User password cannot be empty.".into());
    }
    if !host_re.is_match(&cfg.hostname) {
        return Err("Invalid hostname: use letters, digits, '-' or '.'.".into());
    }

    let root_pw = if cfg.root_password.is_empty() {
        "ubuntu"
    } else {
        &cfg.root_password
    };
    let tz = if cfg.timezone.trim().is_empty() {
        "UTC"
    } else {
        cfg.timezone.trim()
    };

    let mut lines = vec![
        "# Generated by Pipa Dual-Boot Studio".to_string(),
        format!("PIPA_USERNAME={}", shell_single_quote(&cfg.username)),
        format!("PIPA_PASSWORD={}", shell_single_quote(&cfg.password)),
        format!("PIPA_ROOT_PASSWORD={}", shell_single_quote(root_pw)),
        format!("PIPA_HOSTNAME={}", shell_single_quote(&cfg.hostname)),
        format!("PIPA_TIMEZONE={}", shell_single_quote(tz)),
        format!("PIPA_AUTOLOGIN={}", if cfg.autologin { "1" } else { "0" }),
    ];

    let ssid = cfg.wifi_ssid.trim();
    if !ssid.is_empty() {
        lines.push(format!("PIPA_WIFI_SSID={}", shell_single_quote(ssid)));
        if !cfg.wifi_pass.is_empty() {
            lines.push(format!(
                "PIPA_WIFI_PASS={}",
                shell_single_quote(&cfg.wifi_pass)
            ));
        }
    }

    Ok(lines.join("\n") + "\n")
}

pub fn map_windows_tz_to_iana(win_tz: &str) -> Option<&'static str> {
    match win_tz.trim() {
        "Dateline Standard Time" => Some("Etc/GMT+12"),
        "UTC-11" => Some("Etc/GMT+11"),
        "Hawaiian Standard Time" => Some("Pacific/Honolulu"),
        "Alaskan Standard Time" => Some("America/Anchorage"),
        "Pacific Standard Time" => Some("America/Los_Angeles"),
        "Mountain Standard Time" => Some("America/Denver"),
        "US Mountain Standard Time" => Some("America/Phoenix"),
        "Central Standard Time" => Some("America/Chicago"),
        "Central America Standard Time" => Some("America/Guatemala"),
        "Eastern Standard Time" => Some("America/New_York"),
        "SA Pacific Standard Time" => Some("America/Bogota"),
        "Atlantic Standard Time" => Some("America/Halifax"),
        "Newfoundland Standard Time" => Some("America/St_Johns"),
        "E. South America Standard Time" => Some("America/Sao_Paulo"),
        "Argentina Standard Time" => Some("America/Buenos_Aires"),
        "UTC" => Some("UTC"),
        "GMT Standard Time" => Some("Europe/London"),
        "Greenwich Standard Time" => Some("Atlantic/Reykjavik"),
        "W. Europe Standard Time" => Some("Europe/Berlin"),
        "Central Europe Standard Time" => Some("Europe/Budapest"),
        "Romance Standard Time" => Some("Europe/Paris"),
        "Central European Standard Time" => Some("Europe/Warsaw"),
        "GTB Standard Time" => Some("Europe/Bucharest"),
        "E. Europe Standard Time" => Some("Europe/Chisinau"),
        "South Africa Standard Time" => Some("Africa/Johannesburg"),
        "Egypt Standard Time" => Some("Africa/Cairo"),
        "FLE Standard Time" => Some("Europe/Kiev"),
        "Turkey Standard Time" => Some("Europe/Istanbul"),
        "Israel Standard Time" => Some("Asia/Jerusalem"),
        "Arabic Standard Time" => Some("Asia/Baghdad"),
        "Arab Standard Time" => Some("Asia/Riyadh"),
        "Russian Standard Time" => Some("Europe/Moscow"),
        "Iran Standard Time" => Some("Asia/Tehran"),
        "Arabian Standard Time" => Some("Asia/Dubai"),
        "Caucasus Standard Time" => Some("Asia/Yerevan"),
        "Afghanistan Standard Time" => Some("Asia/Kabul"),
        "Pakistan Standard Time" => Some("Asia/Karachi"),
        "West Asia Standard Time" => Some("Asia/Tashkent"),
        "India Standard Time" => Some("Asia/Kolkata"),
        "Sri Lanka Standard Time" => Some("Asia/Colombo"),
        "Nepal Standard Time" => Some("Asia/Kathmandu"),
        "Bangladesh Standard Time" => Some("Asia/Dhaka"),
        "Central Asia Standard Time" => Some("Asia/Almaty"),
        "Myanmar Standard Time" => Some("Asia/Yangon"),
        "SE Asia Standard Time" => Some("Asia/Bangkok"),
        "China Standard Time" => Some("Asia/Shanghai"),
        "Singapore Standard Time" => Some("Asia/Singapore"),
        "Taipei Standard Time" => Some("Asia/Taipei"),
        "W. Australia Standard Time" => Some("Australia/Perth"),
        "Tokyo Standard Time" => Some("Asia/Tokyo"),
        "Korea Standard Time" => Some("Asia/Seoul"),
        "Cen. Australia Standard Time" => Some("Australia/Adelaide"),
        "AUS Eastern Standard Time" => Some("Australia/Sydney"),
        "E. Australia Standard Time" => Some("Australia/Brisbane"),
        "New Zealand Standard Time" => Some("Pacific/Auckland"),
        _ => None,
    }
}

pub fn detect_pc_iana_timezone() -> String {
    #[cfg(windows)]
    {
        use winreg::enums::HKEY_LOCAL_MACHINE;
        use winreg::RegKey;
        if let Ok(key) = RegKey::predef(HKEY_LOCAL_MACHINE)
            .open_subkey(r"SYSTEM\CurrentControlSet\Control\TimeZoneInformation")
        {
            if let Ok(tz_key) = key.get_value::<String, _>("TimeZoneKeyName") {
                if let Some(iana) = map_windows_tz_to_iana(&tz_key) {
                    return iana.to_string();
                }
            }
        }
    }
    #[cfg(unix)]
    {
        if let Ok(tz) = std::env::var("TZ") {
            let trimmed = tz.trim();
            if trimmed.contains('/') && !trimmed.starts_with(':') {
                return trimmed.to_string();
            }
        }
        if let Ok(target) = std::fs::canonicalize("/etc/localtime") {
            let s = target.to_string_lossy();
            if let Some((_, zone)) = s.split_once("/zoneinfo/") {
                return zone.to_string();
            }
        }
        if let Ok(content) = std::fs::read_to_string("/etc/timezone") {
            let t = content.trim();
            if !t.is_empty() {
                return t.to_string();
            }
        }
    }
    "UTC".to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn make_probe(disk_gib: u64, sector_bytes: u64, has_linux: bool, ud_not_last: bool) -> ProbeInfo {
        let disk_bytes = disk_gib * 1_073_741_824;
        let rescue_start_512 = 33_000_000u64;
        let rescue_size_512 = 554_432u64;
        let ud_start_512 = 33_554_432u64;
        let total_512 = disk_bytes / 512;
        let ud_size_512 = total_512 - ud_start_512 - 1024;

        let mut lines = vec![
            "BEGIN".into(),
            "VERSION=1".into(),
            "DISK=/dev/sda".into(),
            format!("DISK_BYTES={}", disk_bytes),
            format!("SECTOR_BYTES={}", sector_bytes),
            format!("TOTAL_SECTORS={}", disk_bytes / sector_bytes),
            "SGDISK_VERIFY=OK".into(),
            "BOOT_A_DEV=/dev/sde12".into(),
            "DTBO_A_DEV=/dev/sde18".into(),
            "USERDATA_DEV=/dev/sda34".into(),
            format!("LINUX_DEV={}", if has_linux { "/dev/sda36" } else { "" }),
            format!("PART=33:rescue:{}:{}:/dev/sda33", rescue_start_512, rescue_size_512),
            format!("PART=34:userdata:{}:{}:/dev/sda34", ud_start_512, ud_size_512),
        ];
        if has_linux {
            lines.push(format!(
                "PART=36:linux:{}:134217728:/dev/sda36",
                total_512 - 134_217_728
            ));
        }
        if ud_not_last {
            lines.push(format!("PART=35:extra:{}:1024:/dev/sda35", total_512 - 2048));
        }
        lines.push("END".into());
        parse_probe_lines(&lines)
    }

    #[test]
    fn test_256gb_plan_exact_alignment() {
        let probe = make_probe(236, 4096, false, false);
        let plan = compute_repartition_plan(&probe, 64, true).unwrap();
        assert_eq!(plan.userdata_start_lba, 33_554_432 / 8);
        assert_eq!(plan.esp_start_lba.unwrap() % 256, 0);
        assert_eq!(plan.linux_start_lba % 256, 0);
        assert_eq!((plan.linux_end_lba + 1) % 256, 0);
        assert_eq!(plan.userdata_end_lba + 1, plan.esp_start_lba.unwrap());
        assert_eq!(plan.esp_end_lba.unwrap() + 1, plan.linux_start_lba);
        assert!((plan.fedora_gib - 64.0).abs() < 0.01);
    }

    #[test]
    fn test_128gb_without_esp() {
        let probe = make_probe(119, 4096, false, false);
        let plan = compute_repartition_plan(&probe, 48, false).unwrap();
        assert!(plan.esp_num.is_none());
        assert_eq!(plan.linux_num, 35);
        assert_eq!(plan.userdata_end_lba + 1, plan.linux_start_lba);
        assert!(plan.android_gib >= 24.0);
    }

    #[test]
    fn test_safety_guards() {
        assert!(compute_repartition_plan(&make_probe(236, 4096, true, false), 64, true).is_err());
        assert!(compute_repartition_plan(&make_probe(236, 4096, false, true), 64, true).is_err());
        assert!(compute_repartition_plan(&make_probe(119, 4096, false, false), 95, true).is_err());
        assert!(compute_repartition_plan(&make_probe(236, 4096, false, false), 16, true).is_err());
    }

    #[test]
    fn test_pipa_identifiers() {
        assert!(assert_product_is_pipa("pipa").is_ok());
        assert!(assert_product_is_pipa("pipa_global").is_ok());
        assert!(assert_product_is_pipa("nabu").is_err());
        assert!(assert_product_is_pipa("").is_err());
    }

    #[test]
    fn test_firstboot_env_and_timezone() {
        assert_eq!(map_windows_tz_to_iana("Bangladesh Standard Time"), Some("Asia/Dhaka"));
        let env = build_firstboot_env(&FirstBootConfig {
            username: "imtiaz".into(),
            password: "p@ss'w$rd".into(),
            root_password: "root".into(),
            hostname: "pipa-fedora".into(),
            timezone: "Asia/Dhaka".into(),
            autologin: true,
            wifi_ssid: "My 'Home' WiFi".into(),
            wifi_pass: "secret'key".into(),
        })
        .unwrap();
        assert!(env.contains("PIPA_USERNAME='imtiaz'"));
        assert!(env.contains("PIPA_AUTOLOGIN=1"));
        assert!(env.contains("PIPA_TIMEZONE='Asia/Dhaka'"));
        assert!(env.contains("PIPA_PASSWORD='p@ss'\"'\"'w$rd'"));
    }

    #[test]
    fn test_parse_probe_lines_dtbo_states() {
        let probe_default = make_probe(236, 4096, false, false);
        assert_eq!(probe_default.dtbo_a_state, "unknown");
        assert_eq!(probe_default.dtbo_b_state, "unknown");

        let lines = vec![
            "BEGIN".into(),
            "VERSION=2".into(),
            "DISK=/dev/sda".into(),
            "DISK_BYTES=253403070464".into(),
            "SECTOR_BYTES=4096".into(),
            "TOTAL_SECTORS=61865984".into(),
            "LINUX_DEV=/dev/sda36".into(),
            "DTBO_A_STATE=empty".into(),
            "DTBO_B_STATE=stock".into(),
            "END".into(),
        ];
        let probe = parse_probe_lines(&lines);
        assert!(probe.has_linux);
        assert_eq!(probe.dtbo_a_state, "empty");
        assert_eq!(probe.dtbo_b_state, "stock");
    }

    #[test]
    fn test_opposite_slot_and_resolve_slots() {
        assert_eq!(opposite_slot("a"), "b");
        assert_eq!(opposite_slot("A"), "b");
        assert_eq!(opposite_slot("b"), "a");
        assert_eq!(opposite_slot(" _B "), "a");

        // Slot A Android via ADB and fastboot
        assert_eq!(
            resolve_slots_from_signals(Some("_a"), None, Some("b"), None),
            ("a".into(), "b".into(), "adb".into())
        );
        assert_eq!(
            resolve_slots_from_signals(None, None, Some("a"), None),
            ("a".into(), "b".into(), "fastboot".into())
        );

        // Slot B Android via OTA (ADB reports _b, or fastboot reports b before Linux install)
        assert_eq!(
            resolve_slots_from_signals(Some("_b"), None, Some("a"), None),
            ("b".into(), "a".into(), "adb".into())
        );
        assert_eq!(
            resolve_slots_from_signals(None, None, Some("b"), None),
            ("b".into(), "a".into(), "fastboot".into())
        );

        // Probe dtbo_b=stock / dtbo_a=empty when Linux is installed
        let mut probe_b_android = make_probe(236, 4096, true, false);
        probe_b_android.dtbo_a_state = "empty".into();
        probe_b_android.dtbo_b_state = "stock".into();
        assert_eq!(
            resolve_slots_from_signals(None, Some(&probe_b_android), Some("a"), None),
            ("b".into(), "a".into(), "probe".into())
        );

        // Probe dtbo_a=stock / dtbo_b=empty when Linux is installed
        let mut probe_a_android = make_probe(236, 4096, true, false);
        probe_a_android.dtbo_a_state = "stock".into();
        probe_a_android.dtbo_b_state = "empty".into();
        assert_eq!(
            resolve_slots_from_signals(None, Some(&probe_a_android), Some("b"), None),
            ("a".into(), "b".into(), "probe".into())
        );

        // Ambiguous DTBO states with has_linux=true ignores fastboot slot and falls back to default
        let mut probe_ambiguous = make_probe(236, 4096, true, false);
        probe_ambiguous.dtbo_a_state = "stock".into();
        probe_ambiguous.dtbo_b_state = "stock".into();
        assert_eq!(
            resolve_slots_from_signals(None, Some(&probe_ambiguous), Some("b"), None),
            ("a".into(), "b".into(), "default".into())
        );

        // Probe without has_linux=true does not use dtbo probe priority and falls through to fastboot
        let mut probe_no_linux = make_probe(236, 4096, false, false);
        probe_no_linux.dtbo_a_state = "empty".into();
        probe_no_linux.dtbo_b_state = "stock".into();
        assert_eq!(
            resolve_slots_from_signals(None, Some(&probe_no_linux), Some("a"), None),
            ("a".into(), "b".into(), "fastboot".into())
        );

        // Manual override beats all other signals; invalid override falls through
        assert_eq!(
            resolve_slots_from_signals(Some("_a"), Some(&probe_a_android), Some("a"), Some("_B")),
            ("b".into(), "a".into(), "manual".into())
        );
        assert_eq!(
            resolve_slots_from_signals(Some("_b"), None, None, Some("invalid")),
            ("b".into(), "a".into(), "adb".into())
        );

        // Default fallback when no signals exist
        assert_eq!(
            resolve_slots_from_signals(None, None, None, None),
            ("a".into(), "b".into(), "default".into())
        );
    }
}
