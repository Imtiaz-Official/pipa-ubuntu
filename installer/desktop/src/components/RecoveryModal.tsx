import { open as openDialog } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  Check,
  Copy,
  Cpu,
  FileCheck2,
  FolderOpen,
  Lock,
  RotateCcw,
  ShieldAlert,
  Terminal,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  BackupFileResult,
  BackupSummary,
  DeviceSnapshot,
  LocalReleaseAssets,
  formatBytes,
} from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  snapshot: DeviceSnapshot;
  assets: LocalReleaseAssets;
  backup: BackupSummary | null;
  busy: boolean;
  onVerifyFileSha256: (path: string) => Promise<BackupFileResult | null>;
  onRamBootUboot: (uBootPath: string) => Promise<void>;
  onRestoreBackup: (backupDir: string) => Promise<void>;
  onRebootRecovery: () => Promise<void>;
  onRemoveDualBoot: (confirmToken: string) => Promise<void>;
  onInstallTools: () => Promise<void>;
  onSetSlotOverride: (slot: string | null) => Promise<void>;
}

type RecoveryTab = "diagnostics" | "boot" | "uninstall";

export function RecoveryModal({
  open,
  onClose,
  snapshot,
  assets,
  backup,
  busy,
  onVerifyFileSha256,
  onRamBootUboot,
  onRestoreBackup,
  onRebootRecovery,
  onRemoveDualBoot,
  onInstallTools,
  onSetSlotOverride,
}: Props) {
  const [tab, setTab] = useState<RecoveryTab>("diagnostics");
  const [verifyPath, setVerifyPath] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [verifyResult, setVerifyResult] = useState<BackupFileResult | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [copiedHash, setCopiedHash] = useState(false);

  const [uBootPath, setUBootPath] = useState("");
  const [backupDir, setBackupDir] = useState("");
  const [removeToken, setRemoveToken] = useState("");

  useEffect(() => {
    if (!open) {
      setRemoveToken("");
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  useEffect(() => {
    if (!verifyPath) {
      const defaultPath =
        assets.fedoraArchive?.path ||
        assets.rootImg?.path ||
        assets.bootImg?.path ||
        assets.installerBootImg?.path ||
        "";
      if (defaultPath) setVerifyPath(defaultPath);
    }
  }, [assets, verifyPath]);

  useEffect(() => {
    if (assets.uBootImg?.path && !uBootPath) {
      setUBootPath(assets.uBootImg.path);
    }
  }, [assets.uBootImg?.path, uBootPath]);

  useEffect(() => {
    if (backup?.dir && !backupDir) {
      setBackupDir(backup.dir);
    }
  }, [backup?.dir, backupDir]);

  if (!open) return null;

  const toolsOk = Boolean(snapshot.adbPath && snapshot.fastbootPath);
  const bootloaderStatus =
    snapshot.fastbootUnlocked === true
      ? "Unlocked"
      : snapshot.fastbootUnlocked === false
      ? "Locked (Mi Unlock required)"
      : "Connect Fastboot to check";

  const quickVerifyTargets = [
    assets.fedoraArchive && { label: "Ubuntu Archive", info: assets.fedoraArchive },
    assets.bootImg && { label: "boot.img", info: assets.bootImg },
    assets.rootImg && { label: "root.img", info: assets.rootImg },
    assets.installerBootImg && { label: "Installer Boot", info: assets.installerBootImg },
    assets.uBootImg && { label: "u-boot-pipa.img", info: assets.uBootImg },
  ].filter(Boolean) as Array<{ label: string; info: NonNullable<LocalReleaseAssets["bootImg"]> }>;

  const handleBrowseVerify = async () => {
    const sel = await openDialog({
      title: "Select Release or Image File to Verify",
      multiple: false,
    });
    if (typeof sel === "string") {
      setVerifyPath(sel);
      setVerifyResult(null);
      setVerifyError(null);
    }
  };

  const handleRunVerify = async () => {
    const target = verifyPath.trim();
    if (!target) return;
    setVerifying(true);
    setVerifyError(null);
    try {
      const res = await onVerifyFileSha256(target);
      setVerifyResult(res);
      if (!res) setVerifyError("Verification did not return a checksum.");
    } catch (err) {
      setVerifyError(String(err));
      setVerifyResult(null);
    } finally {
      setVerifying(false);
    }
  };

  const handleCopySha = async () => {
    if (!verifyResult?.sha256) return;
    try {
      await navigator.clipboard.writeText(verifyResult.sha256);
      setCopiedHash(true);
      setTimeout(() => setCopiedHash(false), 1800);
    } catch {
      // Ignore clipboard permission errors in restricted webviews
    }
  };

  const handleBrowseUBoot = async () => {
    const sel = await openDialog({
      title: "Select u-boot-pipa.img",
      multiple: false,
      filters: [{ name: "U-Boot Image", extensions: ["img"] }],
    });
    if (typeof sel === "string") {
      setUBootPath(sel);
    }
  };

  const aSlot = (snapshot.androidSlot || "a").toLowerCase();
  const lSlot = (snapshot.linuxSlot || "b").toLowerCase();
  const aUpper = aSlot.toUpperCase();
  const lUpper = lSlot.toUpperCase();
  const slotSource = snapshot.slotSource || "default";
  const overrideMode: "auto" | "a" | "b" =
    slotSource === "manual" ? (aSlot === "b" ? "b" : "a") : "auto";

  const handleBrowseBackupDir = async () => {
    const sel = await openDialog({
      title: "Select Stock Backup Folder (boot_a/dtbo_a or boot_b/dtbo_b)",
      directory: true,
      multiple: false,
    });
    if (typeof sel === "string") {
      setBackupDir(sel);
    }
  };

  const tabs: Array<{ id: RecoveryTab; label: string }> = [
    { id: "diagnostics", label: "Diagnostics & Checksum" },
    { id: "boot", label: `U-Boot & Slot ${aUpper} Restore` },
    { id: "uninstall", label: "Uninstall Dual-Boot" },
  ];

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Recovery and Diagnostic Tools"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div className="w-full max-w-xl max-h-[84vh] flex flex-col bg-[#13161C] border border-[#222630] rounded-xl shadow-[0_24px_56px_rgba(0,0,0,0.75)] overflow-hidden">
        {/* Compact Modal Header */}
        <div className="px-5 py-3.5 border-b border-[#1F232C] flex items-center justify-between gap-3 shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <Wrench className="w-4 h-4 text-[#2F81F7] shrink-0" />
            <h2 className="text-[13.5px] font-semibold text-[#F3F4F6] truncate">
              Recovery &amp; Diagnostic Tools
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Recovery Tools"
            className="p-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Clean Segmented Tabs */}
        <div className="px-5 pt-3 pb-2.5 bg-[#0E1014] border-b border-[#1F232C] shrink-0">
          <div className="grid grid-cols-3 gap-1 p-1 rounded-lg bg-[#090B0E] border border-[#1C2029]">
            {tabs.map((t) => {
              const active = tab === t.id;
              return (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTab(t.id)}
                  className={`py-1.5 px-2.5 rounded-md text-[11.5px] font-medium transition-colors cursor-pointer truncate ${
                    active
                      ? t.id === "uninstall"
                        ? "bg-[#2A1418] text-[#FCA5A5] border border-[#5B232B]"
                        : "bg-[#1A1E26] text-[#F3F4F6] border border-[#2B313F]"
                      : "text-[#9CA3AF] hover:text-[#F3F4F6] border border-transparent"
                  }`}
                >
                  {t.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Focused Tab Content */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4 bg-[#0B0C0F]">
          {tab === "diagnostics" && (
            <>
              <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Cpu className="w-3.5 h-3.5 text-[#2F81F7]" />
                    <h3 className="text-xs font-semibold text-[#F3F4F6]">
                      Hardware &amp; USB Drivers
                    </h3>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onInstallTools}
                    className="px-2.5 py-1 rounded-md bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-[11px] font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 cursor-pointer"
                  >
                    <Wrench className="w-3 h-3 text-[#9CA3AF]" />
                    Verify Tools
                  </button>
                </div>

                <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg grid grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x divide-[#1F232C] text-xs">
                  <div className="p-3 space-y-1">
                    <div className="text-[11px] text-[#6B7280]">Bootloader</div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                          snapshot.fastbootUnlocked === true
                            ? "bg-[#2EA043]"
                            : snapshot.fastbootUnlocked === false
                            ? "bg-[#F87171]"
                            : "bg-[#6B7280]"
                        }`}
                      />
                      <span className="font-mono text-[#F3F4F6] text-[11.5px]">{bootloaderStatus}</span>
                    </div>
                  </div>
                  <div className="p-3 space-y-1">
                    <div className="text-[11px] text-[#6B7280]">Platform Tools</div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                          toolsOk ? "bg-[#2EA043]" : "bg-[#C27803]"
                        }`}
                      />
                      <span className="font-mono text-[#F3F4F6] text-[11.5px] truncate">
                        {toolsOk ? "Ready (ADB & Fastboot)" : "Missing — click Verify Tools"}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                  <div className="space-y-1 min-w-0">
                    <div className="text-[11px] text-[#6B7280]">
                      Dual-Boot Slot Mapping{" "}
                      <span className="font-mono text-[#9CA3AF]">({slotSource})</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 font-mono text-[11.5px]">
                      <span className="inline-flex items-center gap-1.5 text-emerald-400">
                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                        Active (Android): Slot {aUpper}
                      </span>
                      <span className="text-[#4B5563]">·</span>
                      <span className="inline-flex items-center gap-1.5 text-[#60A5FA]">
                        <span className="w-1.5 h-1.5 rounded-full bg-[#2F81F7]" />
                        Target (Linux): Slot {lUpper}
                      </span>
                    </div>
                  </div>

                  <div className="inline-flex items-center gap-0.5 p-0.5 rounded-md bg-[#090B0E] border border-[#1C2029] shrink-0">
                    {(
                      [
                        { id: "auto", label: "Auto", arg: null },
                        { id: "a", label: "Android: A", arg: "a" },
                        { id: "b", label: "Android: B", arg: "b" },
                      ] as const
                    ).map((opt) => {
                      const active = overrideMode === opt.id;
                      return (
                        <button
                          key={opt.id}
                          type="button"
                          disabled={busy}
                          onClick={() => onSetSlotOverride(opt.arg)}
                          className={`px-2 py-1 rounded text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-45 ${
                            active
                              ? "bg-[#1A1E26] text-[#F3F4F6] border border-[#2B313F]"
                              : "text-[#9CA3AF] hover:text-[#F3F4F6] border border-transparent"
                          }`}
                        >
                          {opt.label}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {snapshot.driverWarning && (
                  <div className="rounded-lg bg-[#1A140B] border border-[#4D3816] p-3 space-y-1">
                    <div className="flex items-start gap-2 text-xs text-[#FCD34D]">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                      <span className="font-medium">{snapshot.driverWarning}</span>
                    </div>
                    <p className="text-[11px] text-[#D1D5DB] leading-relaxed pl-5">
                      Open <span className="font-mono text-[#F3F4F6]">devmgmt.msc</span>, right-click the Fastboot device, select{" "}
                      <span className="text-[#F3F4F6]">Update driver → Let me pick from a list</span>, and choose{" "}
                      <span className="font-mono text-[#F3F4F6]">Android Bootloader Interface</span>.
                    </p>
                  </div>
                )}
              </section>

              <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <FileCheck2 className="w-3.5 h-3.5 text-[#2F81F7]" />
                    <h3 className="text-xs font-semibold text-[#F3F4F6]">Verify File SHA-256</h3>
                  </div>
                  {quickVerifyTargets.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1">
                      {quickVerifyTargets.map((item) => {
                        const active = verifyPath === item.info.path;
                        return (
                          <button
                            key={item.info.path}
                            type="button"
                            onClick={() => {
                              setVerifyPath(item.info.path);
                              setVerifyResult(null);
                              setVerifyError(null);
                            }}
                            className={`px-2 py-0.5 rounded text-[10.5px] font-mono border transition-colors cursor-pointer ${
                              active
                                ? "bg-[#2F81F7]/15 border-[#2F81F7]/60 text-[#F3F4F6]"
                                : "bg-[#0D0F13] border-[#1F232C] text-[#9CA3AF] hover:text-[#F3F4F6]"
                            }`}
                          >
                            {item.label}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={verifyPath}
                    onChange={(e) => setVerifyPath(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !busy && !verifying && verifyPath.trim()) {
                        handleRunVerify();
                      }
                    }}
                    placeholder="Select Ubuntu archive, boot.img, root.img..."
                    className="flex-1 min-w-0 rounded-lg bg-[#0D0F13] border border-[#222630] px-3 py-1.5 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7]"
                  />
                  <button
                    type="button"
                    disabled={busy || verifying}
                    onClick={handleBrowseVerify}
                    className="px-2.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5 text-[#9CA3AF]" />
                    Browse
                  </button>
                  <button
                    type="button"
                    disabled={busy || verifying || !verifyPath.trim()}
                    onClick={handleRunVerify}
                    className="px-3 py-1.5 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-medium transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    {verifying ? "Hashing..." : "Verify"}
                  </button>
                </div>

                {verifyError && (
                  <div className="rounded-lg bg-[#1A1114] border border-[#4A1D24] px-3 py-2 text-xs text-[#FCA5A5]">
                    {verifyError}
                  </div>
                )}

                {verifyResult && (
                  <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg p-3 space-y-2">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="font-mono text-[#F3F4F6] truncate">{verifyResult.fileName}</span>
                      <span className="font-mono text-[#9CA3AF] tabular-nums shrink-0">
                        {formatBytes(verifyResult.bytes)}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 bg-[#13161C] border border-[#1F232C] rounded-md px-2.5 py-1.5">
                      <code className="flex-1 text-[11px] font-mono text-[#93C5FD] break-all select-all">
                        {verifyResult.sha256}
                      </code>
                      <button
                        type="button"
                        onClick={handleCopySha}
                        className="px-2 py-1 rounded bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-[11px] text-[#E5E7EB] inline-flex items-center gap-1 transition-colors cursor-pointer shrink-0"
                      >
                        {copiedHash ? (
                          <>
                            <Check className="w-3 h-3 text-[#2EA043]" />
                            Copied
                          </>
                        ) : (
                          <>
                            <Copy className="w-3 h-3 text-[#9CA3AF]" />
                            Copy
                          </>
                        )}
                      </button>
                    </div>
                  </div>
                )}
              </section>
            </>
          )}

          {tab === "boot" && (
            <>
              <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Terminal className="w-3.5 h-3.5 text-[#2F81F7]" />
                    <h3 className="text-xs font-semibold text-[#F3F4F6]">
                      RAM-Test U-Boot (<span className="font-mono">u-boot-pipa.img</span>)
                    </h3>
                  </div>
                  {assets.uBootImg && (
                    <span className="text-[11px] font-mono text-[#3FB97C] tabular-nums">
                      {formatBytes(assets.uBootImg.sizeBytes)}
                    </span>
                  )}
                </div>
                <p className="text-[11.5px] text-[#9CA3AF] leading-relaxed">
                  Boots U-Boot directly in tablet memory via Fastboot without touching flash partitions.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={uBootPath}
                    onChange={(e) => setUBootPath(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !busy && uBootPath.trim()) {
                        onRamBootUboot(uBootPath.trim());
                      }
                    }}
                    placeholder="Path to u-boot-pipa.img..."
                    className="flex-1 min-w-0 rounded-lg bg-[#0D0F13] border border-[#222630] px-3 py-1.5 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7]"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleBrowseUBoot}
                    className="px-2.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5 text-[#9CA3AF]" />
                    Browse
                  </button>
                  <button
                    type="button"
                    disabled={busy || !uBootPath.trim()}
                    onClick={() => onRamBootUboot(uBootPath.trim())}
                    className="px-3 py-1.5 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-medium transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    RAM-Boot
                  </button>
                </div>
              </section>

              <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <RotateCcw className="w-3.5 h-3.5 text-[#2F81F7]" />
                    <h3 className="text-xs font-semibold text-[#F3F4F6]">
                      Restore Stock Slot {aUpper} Backup
                    </h3>
                  </div>
                  {backup && (
                    <span className="text-[11px] font-mono text-[#9CA3AF] tabular-nums">
                      {backup.files.length} backed up files
                    </span>
                  )}
                </div>
                <p className="text-[11.5px] text-[#9CA3AF] leading-relaxed">
                  Flashes saved <span className="font-mono text-[#E5E7EB]">boot_a/dtbo_a</span> or{" "}
                  <span className="font-mono text-[#E5E7EB]">boot_b/dtbo_b</span> back to Android
                  Slot {aUpper} and boots HyperOS.
                </p>
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={backupDir}
                    onChange={(e) => setBackupDir(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !busy && backupDir.trim()) {
                        onRestoreBackup(backupDir.trim());
                      }
                    }}
                    placeholder="Backup folder path..."
                    className="flex-1 min-w-0 rounded-lg bg-[#0D0F13] border border-[#222630] px-3 py-1.5 text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#2F81F7]"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleBrowseBackupDir}
                    className="px-2.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5 text-[#9CA3AF]" />
                    Folder
                  </button>
                  <button
                    type="button"
                    disabled={busy || !backupDir.trim()}
                    onClick={() => onRestoreBackup(backupDir.trim())}
                    className="px-3 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#F3F4F6] transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    Restore Slot {aUpper}
                  </button>
                </div>
              </section>

              <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <ShieldAlert className="w-3.5 h-3.5 text-amber-400" />
                    <h3 className="text-xs font-semibold text-[#F3F4F6]">
                      Boot Mi Recovery (Wipe Android Data)
                    </h3>
                  </div>
                  <span className="text-[11px] font-mono text-[#9CA3AF]">
                    Slot {aUpper}
                  </span>
                </div>
                <p className="text-[11.5px] text-[#9CA3AF] leading-relaxed">
                  Activates Android Slot {aUpper} and reboots into Mi Recovery. After repartitioning, select{" "}
                  <span className="font-mono text-[#E5E7EB]">Wipe Data &rarr; Wipe All Data</span> so HyperOS formats the smaller{" "}
                  <span className="font-mono text-[#E5E7EB]">userdata</span> partition cleanly.
                </p>
                <div className="flex items-center justify-end">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onRebootRecovery()}
                    className="px-3 py-1.5 rounded-lg bg-amber-500/15 hover:bg-amber-500/25 border border-amber-500/35 text-xs font-medium text-amber-300 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
                  >
                    Boot Mi Recovery (Slot {aUpper})
                  </button>
                </div>
              </section>
            </>
          )}

          {tab === "uninstall" && (
            <section className="rounded-xl bg-[#1A1114] border border-[#4A1D24] p-4 space-y-3.5">
              <div className="flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 text-[#F87171] shrink-0 mt-0.5" />
                <div className="space-y-1">
                  <h3 className="text-xs font-semibold text-[#FEE2E2]">
                    Uninstall Dual-Boot &amp; Reclaim Stock Storage
                  </h3>
                  <p className="text-[11.5px] text-[#FCA5A5] leading-relaxed">
                    Deletes the Ubuntu <span className="font-mono">linux</span> and <span className="font-mono">esp</span> partitions, restores{" "}
                    <span className="font-mono">userdata</span> to full UFS capacity, and sets Slot {aUpper} active. Android{" "}
                    <span className="font-mono">userdata</span> must be formatted/restored once afterward.
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2.5 pt-1">
                <span className="text-xs text-[#D1D5DB] flex items-center gap-1.5">
                  <Lock className="w-3.5 h-3.5 text-[#F87171]" />
                  Type <span className="font-mono text-[#FCA5A5] font-semibold">REMOVE_DUALBOOT</span>:
                </span>
                <input
                  type="text"
                  value={removeToken}
                  onChange={(e) => setRemoveToken(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !busy && removeToken.trim() === "REMOVE_DUALBOOT") {
                      onRemoveDualBoot(removeToken.trim());
                    }
                  }}
                  placeholder="REMOVE_DUALBOOT"
                  className="w-44 rounded-lg px-3 py-1.5 text-xs font-mono bg-[#0D0F13] border border-[#4A1D24] text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none focus:border-[#EF4444]"
                />
                <button
                  type="button"
                  disabled={busy || removeToken.trim() !== "REMOVE_DUALBOOT"}
                  onClick={() => onRemoveDualBoot(removeToken.trim())}
                  className="px-3.5 py-1.5 rounded-lg bg-[#B91C1C] hover:bg-[#DC2626] text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                  Uninstall &amp; Reclaim
                </button>
              </div>
            </section>
          )}
        </div>

        {/* Compact Footer */}
        <div className="px-5 py-2.5 border-t border-[#1F232C] bg-[#0E1014] flex items-center justify-end shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="px-3.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] transition-colors cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
