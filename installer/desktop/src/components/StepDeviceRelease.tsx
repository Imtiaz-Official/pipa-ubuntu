import { Download, FileArchive, FolderOpen, HardDriveDownload, RefreshCw, Wrench } from "lucide-react";
import { DeviceSnapshot, LocalReleaseAssets, formatBytes } from "../types";
import { Pad6DeviceCard } from "./Pad6DeviceCard";

interface Props {
  snapshot: DeviceSnapshot;
  assets: LocalReleaseAssets;
  releaseMode: "local" | "github";
  busy: boolean;
  onSetReleaseMode: (mode: "local" | "github") => void;
  onBrowseZip: () => void;
  onBrowseFolder: () => void;
  onAutoScan: () => void;
  onDownloadRelease: () => void;
  onInstallTools: () => void;
}

export function StepDeviceRelease({
  snapshot,
  assets,
  releaseMode,
  busy,
  onSetReleaseMode,
  onBrowseZip,
  onBrowseFolder,
  onAutoScan,
  onDownloadRelease,
  onInstallTools,
}: Props) {
  const hasFedora = Boolean(assets.fedoraArchive || (assets.bootImg && assets.rootImg));
  const toolsOk = Boolean(snapshot.adbPath && snapshot.fastbootPath);

  const diagRows = [
    {
      label: "Android (ADB)",
      ok: snapshot.adbState === "device",
      warn: snapshot.adbState === "unauthorized" || snapshot.adbState === "offline",
      status:
        snapshot.adbState === "device"
          ? "Ready"
          : snapshot.adbState === "none"
          ? "Offline"
          : snapshot.adbState === "unauthorized"
          ? "Unauthorized"
          : "Offline",
      value:
        snapshot.adbState === "device"
          ? `${snapshot.adbSerial} · ${snapshot.adbModel || snapshot.adbProduct || "pipa"}`
          : snapshot.adbState === "unauthorized"
          ? `${snapshot.adbSerial} — Allow USB Debugging prompt`
          : "Not connected in Android",
    },
    {
      label: "Fastboot Bootloader",
      ok: Boolean(snapshot.fastbootSerial),
      warn: Boolean(snapshot.driverWarning),
      status: snapshot.fastbootSerial ? "Ready" : snapshot.driverWarning ? "No Driver" : "Offline",
      value: snapshot.fastbootSerial
        ? (() => {
            const fbSlot = snapshot.fastbootSlot.toLowerCase();
            const slotText =
              fbSlot === "a" || fbSlot === "b"
                ? `Slot ${fbSlot.toUpperCase()} (${
                    fbSlot === (snapshot.androidSlot || "a").toLowerCase() ? "Android" : "Linux"
                  })`
                : "Slot ?";
            return `${snapshot.fastbootSerial} · ${slotText}${
              snapshot.fastbootUnlocked !== null
                ? ` · ${snapshot.fastbootUnlocked ? "Unlocked" : "Locked"}`
                : ""
            }`;
          })()
        : snapshot.driverWarning || "Hold Vol Down + Power for Fastboot",
    },
    {
      label: snapshot.mode === "fedora_os" ? "Ubuntu USB Serial" : "Installer USB Serial",
      ok: Boolean(snapshot.serialPort),
      warn: false,
      status:
        snapshot.mode === "fedora_os"
          ? "Linux OS"
          : snapshot.serialPort
          ? "Active"
          : "Standby",
      value:
        snapshot.mode === "fedora_os"
          ? `${snapshot.serialPort} (Booted Ubuntu USB Gadget — not Installer)`
          : snapshot.serialPort
          ? `${snapshot.serialPort} (USB Gadget VID_0525)`
          : "Auto-boots RAM kernel during Probe & Flash",
    },
    {
      label: "Platform Tools (ADB/FB)",
      ok: toolsOk,
      warn: !toolsOk,
      status: toolsOk ? "Ready" : "Missing",
      value: toolsOk ? snapshot.fastbootPath || "Detected" : "Click Install Tools to fetch Google zip",
    },
  ];

  const assetItems = [
    {
      name: "Ubuntu 26.04",
      ready: hasFedora,
      optional: false,
      fileText: assets.fedoraArchive
        ? `${assets.fedoraArchive.name} (${formatBytes(assets.fedoraArchive.sizeBytes)})`
        : assets.bootImg && assets.rootImg
        ? `boot.img + root.img (${formatBytes(assets.rootImg.sizeBytes)})`
        : "Select local .zip/.folder or download from GitHub",
    },
    {
      name: "Zero-TWRP Installer Boot",
      ready: Boolean(assets.installerBootImg),
      optional: false,
      fileText: assets.installerBootImg
        ? `${assets.installerBootImg.name} (${formatBytes(assets.installerBootImg.sizeBytes)})`
        : "Included in PipaDualBoot-Installer.zip or Auto-Download",
    },
    {
      name: "DualBoot Android APK",
      ready: Boolean(assets.dualbootApk),
      optional: true,
      fileText: assets.dualbootApk
        ? `${assets.dualbootApk.name} (${formatBytes(assets.dualbootApk.sizeBytes)})`
        : "Optional 1-tap switcher app for HyperOS",
    },
    {
      name: "U-Boot Mainline Boot",
      ready: Boolean(assets.uBootImg),
      optional: true,
      fileText: assets.uBootImg
        ? `${assets.uBootImg.name} (${formatBytes(assets.uBootImg.sizeBytes)})`
        : "Optional RAM-bootable U-Boot image (u-boot-pipa.img)",
    },
  ];

  return (
    <div className="space-y-4">
      <Pad6DeviceCard snapshot={snapshot} />

      {/* USB Interfaces & Platform Tools */}
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-[#F3F4F6]">USB Interfaces & Platform Tools</h3>
            <p className="text-xs text-[#9CA3AF]">
              Hardware-verified transport detection (strictly excludes Bluetooth COM ports).
            </p>
          </div>
          <button
            onClick={onInstallTools}
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <Wrench className="w-3.5 h-3.5 text-[#9CA3AF]" />
            {toolsOk ? "Verify Tools" : "Install Tools"}
          </button>
        </div>

        <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg grid grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 divide-[#1F232C] overflow-hidden">
          {diagRows.map((d, idx) => (
            <div
              key={d.label}
              className={`px-3.5 py-2.5 space-y-1 ${
                idx % 2 === 1 ? "sm:border-l sm:border-[#1F232C]" : ""
              } ${idx >= 2 ? "sm:border-t sm:border-[#1F232C]" : ""}`}
            >
              <div className="flex items-center justify-between gap-3">
                <span className="text-xs font-medium text-[#9CA3AF]">{d.label}</span>
                <span className="inline-flex items-center gap-1.5 text-xs font-medium shrink-0">
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      d.ok ? "bg-emerald-400" : d.warn ? "bg-amber-400" : "bg-[#6B7280]"
                    }`}
                  />
                  <span
                    className={
                      d.ok ? "text-emerald-400" : d.warn ? "text-amber-400" : "text-[#9CA3AF]"
                    }
                  >
                    {d.status}
                  </span>
                </span>
              </div>
              <p
                className={`text-xs truncate font-mono ${
                  d.ok ? "text-[#F3F4F6]" : "text-[#6B7280]"
                }`}
                title={d.value}
              >
                {d.value}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* Release Artifacts */}
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3.5">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3 className="text-sm font-semibold text-[#F3F4F6]">Release Artifacts</h3>
            <p className="text-xs text-[#9CA3AF]">
              Load an already-downloaded release archive or fetch the latest GitHub build.
            </p>
          </div>
          <button
            onClick={onAutoScan}
            disabled={busy}
            className="px-3 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <RefreshCw className="w-3.5 h-3.5 text-[#9CA3AF]" />
            Auto-Scan PC
          </button>
        </div>

        {/* Segmented Source Switcher */}
        <div className="bg-[#0D0F13] border border-[#1C2029] grid grid-cols-2 gap-1 p-1 rounded-lg">
          <button
            onClick={() => onSetReleaseMode("local")}
            className={`py-1.5 px-3 rounded-md text-xs font-medium flex items-center justify-center gap-2 transition-colors cursor-pointer ${
              releaseMode === "local"
                ? "bg-[#1E232E] text-[#F3F4F6] border border-[#282E3B]"
                : "text-[#9CA3AF] hover:text-[#F3F4F6] border border-transparent"
            }`}
          >
            <FolderOpen className="w-3.5 h-3.5" />
            Local Archive
          </button>
          <button
            onClick={() => onSetReleaseMode("github")}
            className={`py-1.5 px-3 rounded-md text-xs font-medium flex items-center justify-center gap-2 transition-colors cursor-pointer ${
              releaseMode === "github"
                ? "bg-[#1E232E] text-[#F3F4F6] border border-[#282E3B]"
                : "text-[#9CA3AF] hover:text-[#F3F4F6] border border-transparent"
            }`}
          >
            <HardDriveDownload className="w-3.5 h-3.5" />
            GitHub Release
          </button>
        </div>

        {releaseMode === "local" ? (
          <div className="flex flex-wrap sm:flex-nowrap items-center gap-2">
            <input
              type="text"
              readOnly
              value={assets.selectedPath || ""}
              placeholder="Choose pipa-ubuntu-26.04-*.zip or extracted folder..."
              className="bg-[#0D0F13] border border-[#1C2029] flex-1 min-w-0 rounded-lg px-3 py-1.5 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7]"
            />
            <button
              onClick={onBrowseZip}
              disabled={busy}
              className="px-3 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
            >
              <FileArchive className="w-3.5 h-3.5 text-[#9CA3AF]" />
              Browse .zip
            </button>
            <button
              onClick={onBrowseFolder}
              disabled={busy}
              className="px-3 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
            >
              <FolderOpen className="w-3.5 h-3.5 text-[#9CA3AF]" />
              Browse Folder
            </button>
          </div>
        ) : (
          <div className="bg-[#0D0F13] border border-[#1C2029] flex items-center justify-between gap-3 rounded-lg px-3.5 py-2.5">
            <div className="text-xs text-[#9CA3AF]">
              Source: <span className="font-mono text-[#F3F4F6]">Imtiaz-Official/pipa-ubuntu</span>
            </div>
            <button
              onClick={onDownloadRelease}
              disabled={busy}
              className="px-3.5 py-1.5 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
            >
              <Download className="w-3.5 h-3.5" />
              Download Latest Release
            </button>
          </div>
        )}

        {/* Asset Checklist Table */}
        <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg divide-y divide-[#1F232C]">
          {assetItems.map((it) => (
            <div key={it.name} className="px-3.5 py-2.5 flex items-center justify-between gap-3">
              <div className="min-w-0">
                <div className="text-xs font-medium text-[#F3F4F6]">{it.name}</div>
                <div className="text-[11px] font-mono text-[#9CA3AF] truncate mt-0.5">
                  {it.fileText}
                </div>
              </div>
              <div className="inline-flex items-center gap-1.5 text-xs font-medium shrink-0">
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    it.ready ? "bg-emerald-400" : it.optional ? "bg-[#6B7280]" : "bg-amber-400"
                  }`}
                />
                <span
                  className={
                    it.ready ? "text-emerald-400" : it.optional ? "text-[#6B7280]" : "text-amber-400"
                  }
                >
                  {it.ready ? "Ready" : it.optional ? "Optional" : "Needed"}
                </span>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
