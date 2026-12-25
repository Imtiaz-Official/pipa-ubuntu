export interface PartitionEntry {
  number: number;
  name: string;
  start512: number;
  size512: number;
  dev: string;
  sizeGib: number;
}

export interface ProbeInfo {
  version: number;
  disk: string;
  diskBytes: number;
  diskGib: number;
  sectorBytes: number;
  totalSectors: number;
  sgdiskVerify: string;
  bootADev: string;
  dtboADev: string;
  bootBDev: string;
  dtboBDev: string;
  userdataDev: string;
  linuxDev: string;
  espDev: string;
  hasLinux: boolean;
  dtboAState: string;
  dtboBState: string;
  partitions: PartitionEntry[];
}

export interface RepartitionPlan {
  sectorBytes: number;
  diskBytes: number;
  userdataNum: number;
  userdataStartLba: number;
  userdataEndLba: number;
  espNum: number | null;
  espStartLba: number | null;
  espEndLba: number | null;
  linuxNum: number;
  linuxStartLba: number;
  linuxEndLba: number;
  androidGib: number;
  espMib: number;
  fedoraGib: number;
  includeEsp: boolean;
  requestedFedoraGib: number;
  maxFedoraGib: number;
}

export interface FirstBootConfig {
  username: string;
  password: string;
  rootPassword: string;
  hostname: string;
  timezone: string;
  autologin: boolean;
  wifiSsid: string;
  wifiPass: string;
}

export interface AssetFileInfo {
  path: string;
  name: string;
  sizeBytes: number;
}

export interface LocalReleaseAssets {
  selectedPath: string | null;
  fedoraArchive: AssetFileInfo | null;
  bootImg: AssetFileInfo | null;
  rootImg: AssetFileInfo | null;
  installerBootImg: AssetFileInfo | null;
  dualbootApk: AssetFileInfo | null;
  uBootImg: AssetFileInfo | null;
}

export interface DeviceSnapshot {
  mode:
    | "none"
    | "adb"
    | "adb_unauth"
    | "adb_offline"
    | "fastboot"
    | "installer"
    | "fedora_os"
    | "wrong_device"
    | "driver_issue";
  adbSerial: string;
  adbState: string;
  adbProduct: string;
  adbModel: string;
  batteryPct: number | null;
  fastbootSerial: string;
  fastbootProduct: string;
  fastbootSlot: string;
  fastbootUnlocked: boolean | null;
  androidSlot: string;
  linuxSlot: string;
  slotSource: string;
  dualbootStatus?: "unknown" | "not_installed" | "installed" | "booted_linux" | string;
  linuxSizeGib?: number | null;
  espPresent?: boolean | null;
  serialPort: string;
  driverWarning: string;
  adbPath: string | null;
  fastbootPath: string | null;
  headline: string;
  detail: string;
  hint: string;
}

export interface BackupFileResult {
  fileName: string;
  bytes: number;
  sha256: string;
}

export interface BackupSummary {
  dir: string;
  files: BackupFileResult[];
}

export interface LogEvent {
  level: string;
  message: string;
  timestamp: string;
}

export interface ProgressEvent {
  percent: number;
  message: string;
  speedMbps: number | null;
  etaSecs: number | null;
}

export function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GiB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${bytes} B`;
}
