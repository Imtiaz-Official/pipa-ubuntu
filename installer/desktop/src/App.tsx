import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open } from "@tauri-apps/plugin-dialog";
import { ArrowLeft, ArrowRight, CheckCircle2, Gauge } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ConsoleDrawer } from "./components/ConsoleDrawer";
import { GptTableModal } from "./components/GptTableModal";
import { RecoveryModal } from "./components/RecoveryModal";
import { Sidebar, STEPS } from "./components/Sidebar";
import { StepAccount } from "./components/StepAccount";
import { StepBackup } from "./components/StepBackup";
import { StepDeviceRelease } from "./components/StepDeviceRelease";
import { StepFlash } from "./components/StepFlash";
import { StepStorage } from "./components/StepStorage";
import { DialogKind, DialogRequest, StudioDialog } from "./components/StudioDialog";
import { TitleBar } from "./components/TitleBar";
import {
  BackupFileResult,
  BackupSummary,
  DeviceSnapshot,
  FirstBootConfig,
  LocalReleaseAssets,
  LogEvent,
  ProbeInfo,
  ProgressEvent,
  RepartitionPlan,
} from "./types";

const INITIAL_SNAPSHOT: DeviceSnapshot = {
  mode: "none",
  adbSerial: "",
  adbState: "none",
  adbProduct: "",
  adbModel: "",
  batteryPct: null,
  fastbootSerial: "",
  fastbootProduct: "",
  fastbootSlot: "",
  fastbootUnlocked: null,
  androidSlot: "a",
  linuxSlot: "b",
  slotSource: "default",
  dualbootStatus: "unknown",
  linuxSizeGib: null,
  espPresent: null,
  serialPort: "",
  driverWarning: "",
  adbPath: null,
  fastbootPath: null,
  headline: "Scanning USB...",
  detail: "Checking ADB, Fastboot & USB Serial",
  hint: "Connect your Xiaomi Pad 6 via USB data cable.",
};

export function App() {
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [snapshot, setSnapshot] = useState<DeviceSnapshot>(INITIAL_SNAPSHOT);
  const [releaseMode, setReleaseMode] = useState<"local" | "github">("local");
  const [assets, setAssets] = useState<LocalReleaseAssets>({
    selectedPath: null,
    fedoraArchive: null,
    bootImg: null,
    rootImg: null,
    installerBootImg: null,
    dualbootApk: null,
    uBootImg: null,
  });
  const [recoveryOpen, setRecoveryOpen] = useState(false);
  const [gptOpen, setGptOpen] = useState(false);
  const [dialogReq, setDialogReq] = useState<DialogRequest | null>(null);
  const dialogResolveRef = useRef<((accepted: boolean) => void) | null>(null);

  const openDialog = useCallback((req: DialogRequest): Promise<boolean> => {
    return new Promise((resolve) => {
      dialogResolveRef.current = resolve;
      setDialogReq(req);
    });
  }, []);

  const showAlert = useCallback(
    (body: string, title = "Pipa Dual-Boot Studio", kind: DialogKind = "info") =>
      openDialog({ title, body, kind, isConfirm: false }),
    [openDialog]
  );

  const showConfirm = useCallback(
    (
      body: string,
      title = "Confirm Action",
      kind: DialogKind = "warning",
      confirmLabel = "Confirm"
    ) => openDialog({ title, body, kind, isConfirm: true, confirmLabel }),
    [openDialog]
  );

  const handleDialogResolve = useCallback((accepted: boolean) => {
    const res = dialogResolveRef.current;
    dialogResolveRef.current = null;
    setDialogReq(null);
    res?.(accepted);
  }, []);
  const [probe, setProbe] = useState<ProbeInfo | null>(null);
  const [probePort, setProbePort] = useState<string | null>(null);
  const [backup, setBackup] = useState<BackupSummary | null>(null);
  const [skipBackup, setSkipBackup] = useState(false);
  const [skipRepart, setSkipRepart] = useState(false);
  const [includeEsp, setIncludeEsp] = useState(true);
  const [fedoraGib, setFedoraGib] = useState(64);
  const [plan, setPlan] = useState<RepartitionPlan | null>(null);
  const [planError, setPlanError] = useState<string | null>(null);
  const [detectedTz, setDetectedTz] = useState("UTC");
  const [accountReviewed, setAccountReviewed] = useState(false);
  const [config, setConfig] = useState<FirstBootConfig>({
    username: "user",
    password: "147147",
    rootPassword: "ubuntu",
    hostname: "pipa-ubuntu",
    timezone: "UTC",
    autologin: false,
    wifiSsid: "",
    wifiPass: "",
  });

  const [logs, setLogs] = useState<LogEvent[]>([]);
  const [consoleVisible, setConsoleVisible] = useState(false);
  const [progress, setProgress] = useState<ProgressEvent>({
    percent: 0,
    message: "Ready.",
    speedMbps: null,
    etaSecs: null,
  });

  const lastTransportKeyRef = useRef<string | null>(null);
  const autoSkippedDualbootRef = useRef(false);
  const pollBusyRef = useRef(false);

  const pushLog = useCallback((level: string, msg: string) => {
    const now = new Date();
    const ts = now.toTimeString().slice(0, 8);
    setLogs((prev) => [...prev.slice(-299), { level, message: msg, timestamp: ts }]);
  }, []);

  const applySnapshot = useCallback(
    (snap: DeviceSnapshot, forceLog = false) => {
      const transportKey = `${snap.mode}|${snap.adbSerial}|${snap.fastbootSerial}|${snap.serialPort}`;
      if (
        forceLog ||
        (lastTransportKeyRef.current !== null && lastTransportKeyRef.current !== transportKey)
      ) {
        const lvl =
          snap.mode === "adb" || snap.mode === "fastboot" || snap.mode === "installer"
            ? "OK"
            : snap.mode === "wrong_device"
            ? "ERR"
            : "INFO";
        pushLog(lvl, `USB Detection: ${snap.headline} — ${snap.detail}`);
      }
      lastTransportKeyRef.current = transportKey;
      setSnapshot(snap);
      if (snap.dualbootStatus === "installed" || snap.dualbootStatus === "booted_linux") {
        if (!autoSkippedDualbootRef.current) {
          autoSkippedDualbootRef.current = true;
          setSkipRepart(true);
        }
      } else if (snap.mode === "none") {
        autoSkippedDualbootRef.current = false;
      }
    },
    [pushLog]
  );

  // Subscribe to Rust push events (logs, progress, and instant USB snapshots)
  useEffect(() => {
    const unlistenLog = listen<LogEvent>("pipa://log", (ev) => {
      setLogs((prev) => [...prev.slice(-299), ev.payload]);
    });
    const unlistenProg = listen<ProgressEvent>("pipa://progress", (ev) => {
      setProgress(ev.payload);
    });
    const unlistenSnap = listen<DeviceSnapshot>("pipa://snapshot", (ev) => {
      applySnapshot(ev.payload, false);
    });

    invoke<string>("get_pc_timezone").then((tz) => {
      setDetectedTz(tz);
      setConfig((c) => ({ ...c, timezone: tz }));
    });
    invoke<LocalReleaseAssets>("scan_local_assets", { selectedPath: null }).then(setAssets);

    return () => {
      unlistenLog.then((f) => f());
      unlistenProg.then((f) => f());
      unlistenSnap.then((f) => f());
    };
  }, [applySnapshot]);

  const pollDevice = useCallback(
    async (manual = false) => {
      if (pollBusyRef.current || busy) return;
      pollBusyRef.current = true;
      try {
        const snap = await invoke<DeviceSnapshot>("get_device_snapshot");
        applySnapshot(snap, manual);
      } finally {
        pollBusyRef.current = false;
      }
    },
    [applySnapshot, busy]
  );

  useEffect(() => {
    pollDevice(false);
  }, [pollDevice]);

  // Recompute LBA plan whenever probe/size/esp changes
  useEffect(() => {
    if (!probe || probe.hasLinux || skipRepart) {
      setPlan(null);
      setPlanError(null);
      return;
    }
    invoke<RepartitionPlan>("preview_repartition_plan", { fedoraGib, includeEsp })
      .then((p) => {
        setPlan(p);
        setPlanError(null);
      })
      .catch((err) => {
        setPlan(null);
        setPlanError(String(err));
      });
  }, [probe, fedoraGib, includeEsp, skipRepart]);

  const runAction = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      const msg = String(e);
      pushLog("ERR", msg);
      setProgress({ percent: 0, message: `Error: ${msg}`, speedMbps: null, etaSecs: null });
      await showAlert(msg, "Pipa Dual-Boot Studio", "error");
    } finally {
      setBusy(false);
      pollDevice(false);
    }
  };

  // --- Handlers ---
  const handleBrowseZip = async () => {
    const sel = await open({
      title: "Select Ubuntu 26.04 Release Archive",
      filters: [{ name: "Ubuntu Release Archive", extensions: ["zip", "zst"] }],
    });
    if (typeof sel === "string") {
      const found = await invoke<LocalReleaseAssets>("scan_local_assets", { selectedPath: sel });
      setAssets(found);
      setReleaseMode("local");
      pushLog("OK", `Selected local release file: ${sel}`);
    }
  };

  const handleBrowseFolder = async () => {
    const sel = await open({ title: "Select Folder Containing Release Files", directory: true });
    if (typeof sel === "string") {
      const found = await invoke<LocalReleaseAssets>("scan_local_assets", { selectedPath: sel });
      setAssets(found);
      setReleaseMode("local");
      pushLog("OK", `Selected release folder: ${sel}`);
    }
  };

  const handleAutoScan = async () => {
    const found = await invoke<LocalReleaseAssets>("scan_local_assets", { selectedPath: null });
    setAssets(found);
    pushLog("INFO", "Scanned Downloads, Compressed, Desktop & workspace for release files.");
  };

  const handleDownloadRelease = () =>
    runAction(async () => {
      const res = await invoke<LocalReleaseAssets>("download_latest_release");
      setAssets(res);
      setReleaseMode("local");
    });

  const handleInstallTools = () =>
    runAction(async () => {
      await invoke("install_platform_tools");
      await pollDevice(true);
    });

  const handleProbe = () =>
    runAction(async () => {
      const [port, info] = await invoke<[string, ProbeInfo]>("probe_tablet", {
        installerBootPath: assets.installerBootImg?.path ?? null,
      });
      setProbePort(port);
      setProbe(info);
      if (info.hasLinux) setSkipRepart(true);
    });

  const handleBackup = () =>
    runAction(async () => {
      const summary = await invoke<BackupSummary>("run_backup", {
        installerBootPath: assets.installerBootImg?.path ?? null,
      });
      setBackup(summary);
    });

  const handleExecuteRepartition = (confirmToken: string) =>
    runAction(async () => {
      const newProbe = await invoke<ProbeInfo>("execute_repartition", {
        fedoraGib,
        includeEsp,
        confirmToken,
      });
      setProbe(newProbe);
      setSkipRepart(true);
      const aUpper = (snapshot.androidSlot || "a").toUpperCase();
      const lUpper = (snapshot.linuxSlot || "b").toUpperCase();
      await showAlert(
        `Repartition complete! Open 'Recovery & Utilities -> Boot Mi Recovery (Slot ${aUpper})' (or hold Vol Up + Power on Slot ${aUpper}) and choose Wipe Data -> Wipe All Data so HyperOS formats userdata cleanly, then continue to Steps 4 & 5 (targets Slot ${lUpper}).`,
        "Repartition Complete",
        "success"
      );
    });

  const handleProvisionExisting = async () => {
    if (!assets.installerBootImg) {
      await showAlert(
        "Select or download pipa-installer-boot.img in Step 1 first so Studio can mount the existing Linux partition safely.",
        "Installer Boot Image Required",
        "warning"
      );
      return;
    }
    const lUpper = (snapshot.linuxSlot || "b").toUpperCase();
    const ok = await showConfirm(
      `Apply '${config.username}@${config.hostname}' (password, timezone${
        config.wifiSsid.trim() ? `, Wi-Fi '${config.wifiSsid.trim()}'` : ""
      }) to your ALREADY-INSTALLED Ubuntu Linux partition without erasing files, then boot Slot ${lUpper}?`,
      "Apply to Existing Ubuntu Install",
      "info",
      "Apply & Reboot"
    );
    if (!ok) return;
    await runAction(async () => {
      const msgText = await invoke<string>("provision_existing_linux", {
        installerBootPath: assets.installerBootImg?.path ?? null,
        cfg: config,
      });
      pushLog("OK", msgText);
      await showAlert(msgText, "Account Provisioned", "success");
    });
  };

  const handleFlash = async (dryRun: boolean) => {
    if (!dryRun) {
      const aSlot = (snapshot.androidSlot || "a").toLowerCase();
      const lSlot = (snapshot.linuxSlot || "b").toLowerCase();
      const aUpper = aSlot.toUpperCase();
      const lUpper = lSlot.toUpperCase();
      const ok = await showConfirm(
        `Flash Ubuntu 26.04 to Slot ${lUpper} (boot_${lSlot} + linux + erase dtbo_${lSlot}) and reboot into Ubuntu?\n\nYour Android Slot ${aUpper} (boot_${aSlot} + dtbo_${aSlot}) will NOT be modified.`,
        `Confirm Slot ${lUpper} Flash`,
        "warning",
        "Flash & Boot"
      );
      if (!ok) return;
    }
    await runAction(async () => {
      await invoke("flash_and_provision", { assets, cfg: config, dryRun });
    });
  };

  const handleInstallApk = async () => {
    let apkPath = assets.dualbootApk?.path;
    if (!apkPath) {
      const sel = await open({
        title: "Select PipaDualBootSwitcher.apk",
        filters: [{ name: "Android APK", extensions: ["apk"] }],
      });
      if (typeof sel !== "string") return;
      apkPath = sel;
    }
    await runAction(async () => {
      await invoke("install_dualboot_apk", { apkPath });
    });
  };

  const handleRestoreAndroid = async () => {
    const aUpper = (snapshot.androidSlot || "a").toUpperCase();
    if (snapshot.mode === "adb") {
      await showAlert(
        `Your Xiaomi Pad 6 is already booted into Android (ADB connected on Slot ${aUpper}).`,
        "Already on Android",
        "info"
      );
      return;
    }
    if (snapshot.mode === "fedora_os") {
      await showAlert(
        `Tablet is currently running Ubuntu 26.04 (${snapshot.serialPort}).\n\nUse the 'Switch to Android' icon inside Ubuntu, or hold Volume Down + Power to enter Fastboot first.`,
        "Ubuntu OS Active",
        "info"
      );
      return;
    }
    const ok = await showConfirm(
      `Switch active boot slot back to Slot ${aUpper} (Android / HyperOS) and reboot?`,
      `Switch to Android (Slot ${aUpper})`,
      "info",
      "Switch & Reboot"
    );
    if (!ok) return;
    await runAction(async () => {
      const msgText = await invoke<string>("restore_android_slot_a");
      pushLog("OK", msgText);
    });
  };

  const handleRebootRecovery = async () => {
    const aUpper = (snapshot.androidSlot || "a").toUpperCase();
    if (snapshot.mode === "fedora_os") {
      await showAlert(
        `Tablet is currently running Ubuntu 26.04 (${snapshot.serialPort}).\n\nHold Volume Down + Power for Fastboot (or switch to Android first) before booting Mi Recovery.`,
        "Ubuntu OS Active",
        "info"
      );
      return;
    }
    const ok = await showConfirm(
      `Switch active slot to Android Slot ${aUpper} and reboot into Mi Recovery?\n\nOnce inside Mi Recovery, select Wipe Data -> Wipe All Data so HyperOS formats Android userdata cleanly after repartitioning.`,
      `Boot Mi Recovery (Slot ${aUpper})`,
      "warning",
      "Boot Mi Recovery"
    );
    if (!ok) return;
    await runAction(async () => {
      const msgText = await invoke<string>("reboot_to_recovery");
      pushLog("OK", msgText);
      setRecoveryOpen(false);
      await showAlert(msgText, "Mi Recovery Booting", "success");
    });
  };

  const handleSetSlotOverride = async (slot: string | null) => {
    await runAction(async () => {
      await invoke("set_android_slot_override", { slot });
      pushLog(
        "INFO",
        slot
          ? `Android slot override set to Slot ${slot.toUpperCase()} (Linux -> Slot ${
              slot === "a" ? "B" : "A"
            }).`
          : "Android slot detection set to Auto."
      );
      await pollDevice(true);
    });
  };

  const handleFixBrightness = () =>
    runAction(async () => {
      await invoke("fix_brightness_adb");
    });

  const handleVerifySha256 = async (path: string): Promise<BackupFileResult | null> => {
    try {
      const res = await invoke<BackupFileResult>("sha256_file", { path });
      pushLog("OK", `SHA-256 (${res.fileName}): ${res.sha256}`);
      return res;
    } catch (e) {
      const msg = String(e);
      pushLog("ERR", msg);
      await showAlert(msg, "SHA-256 Verification", "error");
      return null;
    }
  };

  const handleRamBootUboot = async (uBootPath?: string) => {
    let target = uBootPath || assets.uBootImg?.path;
    if (!target) {
      const sel = await open({
        title: "Select Mainline U-Boot Image (u-boot-pipa.img)",
        filters: [{ name: "Boot Image", extensions: ["img"] }],
      });
      if (typeof sel !== "string") return;
      target = sel;
    }
    await runAction(async () => {
      const msgText = await invoke<string>("ram_boot_uboot", { uBootPath: target });
      pushLog("OK", msgText);
      await showAlert(msgText, "U-Boot RAM Boot", "success");
    });
  };

  const handleRestoreBackup = async (backupDir?: string) => {
    let targetDir = backupDir || backup?.dir;
    if (!targetDir) {
      const sel = await open({
        title: "Select Safety Backup Folder",
        directory: true,
      });
      if (typeof sel !== "string") return;
      targetDir = sel;
    }
    const aSlot = (snapshot.androidSlot || "a").toLowerCase();
    const aUpper = aSlot.toUpperCase();
    const ok = await showConfirm(
      `Restore stock boot_${aSlot} and dtbo_${aSlot} (or matching backed-up slot image) from:\n${targetDir}\n\nMake sure the tablet is in Fastboot or ADB mode.`,
      "Confirm Stock Boot Restore",
      "warning",
      `Restore Slot ${aUpper}`
    );
    if (!ok) return;
    await runAction(async () => {
      const msgText = await invoke<string>("restore_stock_boot_backup", {
        backupDir: targetDir,
      });
      pushLog("OK", msgText);
      setRecoveryOpen(false);
      await showAlert(msgText, "Stock Boot Restored", "success");
    });
  };

  const handleRemoveDualBoot = async (confirmToken?: string) => {
    const ok = await showConfirm(
      "Remove Ubuntu Linux & EFI ESP partitions and reclaim storage back into Android userdata?\n\nThis will erase Ubuntu Linux and requires Android userdata to be formatted/restored.",
      "Confirm Remove Dual-Boot",
      "error",
      "Remove & Reclaim"
    );
    if (!ok) return;
    await runAction(async () => {
      const msgText = await invoke<string>("remove_dualboot_reclaim_storage", {
        installerBootPath: assets.installerBootImg?.path ?? null,
        confirmToken: confirmToken ?? "REMOVE_DUALBOOT",
      });
      pushLog("OK", msgText);
      setProbe(null);
      setSkipRepart(false);
      setRecoveryOpen(false);
      await showAlert(msgText, "Dual-Boot Removed", "success");
    });
  };

  const navigateStep = (nextIdx: number) => {
    const clamped = Math.max(0, Math.min(STEPS.length - 1, nextIdx));
    if (step === 3 && clamped !== 3 && config.username && config.password && config.hostname) {
      setAccountReviewed(true);
    }
    setStep(clamped);
  };

  const stepDone = [
    Boolean(assets.fedoraArchive || (assets.bootImg && assets.rootImg)),
    Boolean(backup || skipBackup),
    Boolean(skipRepart || probe?.hasLinux),
    Boolean(
      accountReviewed &&
        /^[a-z_][a-z0-9_-]{0,31}$/.test(config.username) &&
        config.password &&
        /^[a-zA-Z0-9][a-zA-Z0-9.-]{0,62}$/.test(config.hostname)
    ),
    false,
  ];

  const maxFedora = plan?.maxFedoraGib ?? 180;

  return (
    <div className="h-screen w-screen flex flex-col bg-[#0B0C0F] text-[#F3F4F6] overflow-hidden">
      <TitleBar snapshot={snapshot} />

      <div className="flex-1 min-h-0 flex">
        <Sidebar
          currentStep={step}
          stepDone={stepDone}
          snapshot={snapshot}
          busy={busy}
          onSelectStep={navigateStep}
          onScan={() => pollDevice(true)}
          onRestoreAndroid={handleRestoreAndroid}
          onFixBrightness={handleFixBrightness}
          onOpenRecovery={() => setRecoveryOpen(true)}
        />

        <main className="flex-1 min-w-0 flex flex-col bg-[#0B0C0F]">
          {/* Step Header */}
          <div className="px-7 py-3.5 border-b border-[#1F232C] bg-[#0B0C0F] flex items-center justify-between shrink-0">
            <div>
              <h1 className="text-[15px] font-semibold tracking-tight text-[#F3F4F6]">
                {STEPS[step].title}
              </h1>
              <p className="text-xs text-[#9CA3AF] mt-0.5">{STEPS[step].sub}</p>
            </div>
            <span className="text-xs font-mono text-[#6B7280] tabular-nums">
              Step {step + 1} of {STEPS.length}
            </span>
          </div>

          {/* Scrollable Step Body */}
          <div className="flex-1 min-h-0 overflow-y-auto px-7 py-5">
            <div className="max-w-4xl mx-auto">
              {step === 0 && (
                <StepDeviceRelease
                  snapshot={snapshot}
                  assets={assets}
                  releaseMode={releaseMode}
                  busy={busy}
                  onSetReleaseMode={setReleaseMode}
                  onBrowseZip={handleBrowseZip}
                  onBrowseFolder={handleBrowseFolder}
                  onAutoScan={handleAutoScan}
                  onDownloadRelease={handleDownloadRelease}
                  onInstallTools={handleInstallTools}
                />
              )}
              {step === 1 && (
                <StepBackup
                  probe={probe}
                  probePort={probePort}
                  backup={backup}
                  skipBackup={skipBackup}
                  busy={busy}
                  hasInstallerBoot={Boolean(assets.installerBootImg)}
                  androidSlot={snapshot.androidSlot}
                  linuxSlot={snapshot.linuxSlot}
                  onToggleSkipBackup={setSkipBackup}
                  onProbe={handleProbe}
                  onRunBackup={handleBackup}
                />
              )}
              {step === 2 && (
                <StepStorage
                  probe={probe}
                  plan={plan}
                  planError={planError}
                  fedoraGib={fedoraGib}
                  maxFedoraGib={maxFedora}
                  includeEsp={includeEsp}
                  skipRepart={skipRepart}
                  busy={busy}
                  hasBackup={Boolean(backup || skipBackup)}
                  onChangeFedoraGib={setFedoraGib}
                  onToggleEsp={setIncludeEsp}
                  onToggleSkipRepart={setSkipRepart}
                  onExecuteRepartition={handleExecuteRepartition}
                  onInspectGpt={() => setGptOpen(true)}
                />
              )}
              {step === 3 && (
                <StepAccount
                  config={config}
                  detectedTimezone={detectedTz}
                  hasInstallerBoot={Boolean(assets.installerBootImg)}
                  busy={busy}
                  onChange={(c) => {
                    setConfig(c);
                    setAccountReviewed(true);
                  }}
                  onProvisionExisting={handleProvisionExisting}
                />
              )}
              {step === 4 && (
                <StepFlash
                  snapshot={snapshot}
                  assets={assets}
                  probe={probe}
                  backup={backup}
                  skipBackup={skipBackup}
                  config={config}
                  busy={busy}
                  onFlash={handleFlash}
                  onInstallApk={handleInstallApk}
                />
              )}
            </div>
          </div>

          {/* Console Drawer + Pinned Footer */}
          <ConsoleDrawer
            logs={logs}
            visible={consoleVisible}
            onToggle={() => setConsoleVisible(!consoleVisible)}
            onClear={() => setLogs([])}
            onCopy={() => {
              navigator.clipboard.writeText(
                logs.map((l) => `[${l.timestamp}] [${l.level}] ${l.message}`).join("\n")
              );
            }}
          />

          <footer className="shrink-0 bg-[#0E1014] border-t border-[#1F232C] relative">
            {/* Hairline top-edge progress bar */}
            <div className="h-[2px] w-full bg-[#191D26] overflow-hidden">
              <div
                style={{ width: `${progress.percent}%` }}
                className={`h-full transition-all duration-150 ${
                  progress.percent >= 100 ? "bg-[#2EA043]" : "bg-[#2F81F7]"
                }`}
              />
            </div>

            <div className="px-5 py-2 flex items-center justify-between gap-4">
              <div className="flex items-center gap-2.5 min-w-0 text-xs tabular-nums">
                {progress.percent >= 100 && !progress.message.startsWith("Error:") && (
                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                )}
                <span
                  className={`truncate ${
                    progress.message.startsWith("Error:")
                      ? "text-[#FCA5A5]"
                      : progress.percent >= 100
                      ? "text-[#D1D5DB]"
                      : "text-[#9CA3AF]"
                  }`}
                >
                  {progress.message}
                </span>
                {progress.speedMbps !== null && progress.speedMbps > 0 && (
                  <span className="text-[11px] font-mono text-emerald-400 inline-flex items-center gap-1 shrink-0">
                    <Gauge className="w-3 h-3" />
                    {progress.speedMbps.toFixed(1)} MB/s
                  </span>
                )}
                {progress.etaSecs !== null && progress.etaSecs > 0 && (
                  <span className="text-[11px] font-mono text-[#6B7280] shrink-0">
                    {progress.etaSecs}s
                  </span>
                )}
                {progress.percent > 0 && (
                  <span
                    className={`px-1.5 py-0.5 leading-none rounded text-[10.5px] font-mono font-medium shrink-0 ${
                      progress.percent >= 100
                        ? "bg-[#2EA043]/15 text-emerald-400"
                        : "bg-[#2F81F7]/15 text-[#93C5FD]"
                    }`}
                  >
                    {Math.round(progress.percent)}%
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => navigateStep(step - 1)}
                  disabled={step === 0}
                  className="px-3 py-1 rounded-lg bg-[#161922] hover:bg-[#1D212D] border border-[#222630] text-xs font-medium text-[#F3F4F6] inline-flex items-center gap-1.5 transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
                >
                  <ArrowLeft className="w-3.5 h-3.5" />
                  Back
                </button>
                <button
                  onClick={() => navigateStep(step + 1)}
                  disabled={step === STEPS.length - 1}
                  className="px-3.5 py-1 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-semibold inline-flex items-center gap-1.5 transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
                >
                  Continue
                  <ArrowRight className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          </footer>
        </main>
      </div>

      <RecoveryModal
        open={recoveryOpen}
        onClose={() => setRecoveryOpen(false)}
        snapshot={snapshot}
        assets={assets}
        backup={backup}
        busy={busy}
        onVerifyFileSha256={handleVerifySha256}
        onRamBootUboot={handleRamBootUboot}
        onRestoreBackup={handleRestoreBackup}
        onRebootRecovery={handleRebootRecovery}
        onRemoveDualBoot={handleRemoveDualBoot}
        onInstallTools={handleInstallTools}
        onSetSlotOverride={handleSetSlotOverride}
      />

      <GptTableModal
        open={gptOpen}
        probe={probe}
        onClose={() => setGptOpen(false)}
      />

      <StudioDialog dialog={dialogReq} onResolve={handleDialogResolve} />
    </div>
  );
}

export default App;
