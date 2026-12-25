use serde::{Deserialize, Serialize};

pub const APP_VERSION: &str = "2.0.0";
pub const GITHUB_REPO: &str = "Imtiaz-Official/pipa-ubuntu";
pub const GITHUB_API_LATEST: &str =
    "https://api.github.com/repos/Imtiaz-Official/pipa-ubuntu/releases/latest";

pub const MIN_ANDROID_GIB: u64 = 24;
pub const MIN_FEDORA_GIB: u64 = 24;
pub const ESP_MIB: u64 = 128;
pub const TAIL_MARGIN_MIB: u64 = 4;
pub const ALIGN_BYTES: u64 = 1_048_576; // 1 MiB

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct PartitionEntry {
    pub number: u32,
    pub name: String,
    pub start_512: u64,
    pub size_512: u64,
    pub dev: String,
    pub size_gib: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProbeInfo {
    pub version: u32,
    pub disk: String,
    pub disk_bytes: u64,
    pub disk_gib: f64,
    pub sector_bytes: u64,
    pub total_sectors: u64,
    pub sgdisk_verify: String,
    pub boot_a_dev: String,
    pub dtbo_a_dev: String,
    pub boot_b_dev: String,
    pub dtbo_b_dev: String,
    pub userdata_dev: String,
    pub linux_dev: String,
    pub esp_dev: String,
    pub has_linux: bool,
    pub dtbo_a_state: String,
    pub dtbo_b_state: String,
    pub partitions: Vec<PartitionEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RepartitionPlan {
    pub sector_bytes: u64,
    pub disk_bytes: u64,
    pub userdata_num: u32,
    pub userdata_start_lba: u64,
    pub userdata_end_lba: u64,
    pub esp_num: Option<u32>,
    pub esp_start_lba: Option<u64>,
    pub esp_end_lba: Option<u64>,
    pub linux_num: u32,
    pub linux_start_lba: u64,
    pub linux_end_lba: u64,
    pub android_gib: f64,
    pub esp_mib: u64,
    pub fedora_gib: f64,
    pub include_esp: bool,
    pub requested_fedora_gib: u64,
    pub max_fedora_gib: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct FirstBootConfig {
    pub username: String,
    pub password: String,
    pub root_password: String,
    pub hostname: String,
    pub timezone: String,
    pub autologin: bool,
    pub wifi_ssid: String,
    pub wifi_pass: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct AssetFileInfo {
    pub path: String,
    pub name: String,
    pub size_bytes: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct LocalReleaseAssets {
    pub selected_path: Option<String>,
    pub fedora_archive: Option<AssetFileInfo>,
    pub boot_img: Option<AssetFileInfo>,
    pub root_img: Option<AssetFileInfo>,
    pub installer_boot_img: Option<AssetFileInfo>,
    pub dualboot_apk: Option<AssetFileInfo>,
    pub u_boot_img: Option<AssetFileInfo>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct DeviceSnapshot {
    pub mode: String, // none | adb | adb_unauth | adb_offline | fastboot | installer | fedora_os | wrong_device | driver_issue
    pub adb_serial: String,
    pub adb_state: String,
    pub adb_product: String,
    pub adb_model: String,
    pub battery_pct: Option<u8>,
    pub fastboot_serial: String,
    pub fastboot_product: String,
    pub fastboot_slot: String,
    pub fastboot_unlocked: Option<bool>,
    pub android_slot: String,
    pub linux_slot: String,
    pub slot_source: String,
    pub dualboot_status: String, // unknown | not_installed | installed | booted_linux
    pub linux_size_gib: Option<f64>,
    pub esp_present: Option<bool>,
    pub serial_port: String,
    pub driver_warning: String,
    pub adb_path: Option<String>,
    pub fastboot_path: Option<String>,
    pub headline: String,
    pub detail: String,
    pub hint: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ReleaseAssetMeta {
    pub name: String,
    pub url: String,
    pub size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LatestReleaseMeta {
    pub tag_name: String,
    pub name: String,
    pub assets: Vec<ReleaseAssetMeta>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BackupFileResult {
    pub file_name: String,
    pub bytes: u64,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BackupSummary {
    pub dir: String,
    pub files: Vec<BackupFileResult>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LogEvent {
    pub level: String,
    pub message: String,
    pub timestamp: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ProgressEvent {
    pub percent: f64,
    pub message: String,
    pub speed_mbps: Option<f64>,
    pub eta_secs: Option<u64>,
}
