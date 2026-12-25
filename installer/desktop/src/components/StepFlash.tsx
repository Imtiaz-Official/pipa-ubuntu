import { AlertCircle, Check, Eye, EyeOff, Play, Smartphone, Terminal } from "lucide-react";
import { useState } from "react";
import { BackupSummary, DeviceSnapshot, FirstBootConfig, LocalReleaseAssets, ProbeInfo } from "../types";

interface Props {
  snapshot: DeviceSnapshot;
  assets: LocalReleaseAssets;
  probe: ProbeInfo | null;
  backup: BackupSummary | null;
  skipBackup: boolean;
  config: FirstBootConfig;
  busy: boolean;
  onFlash: (dryRun: boolean) => void;
  onInstallApk: () => void;
}

export function StepFlash({
  snapshot,
  assets,
  probe,
  backup,
  skipBackup,
  config,
  busy,
  onFlash,
  onInstallApk,
}: Props) {
  const [showPass, setShowPass] = useState(false);
  const hasFedora = Boolean(assets.fedoraArchive || (assets.bootImg && assets.rootImg));
  const hasBackup = Boolean(backup || skipBackup);
  const aSlot = (snapshot.androidSlot || "a").toLowerCase();
  const lSlot = (snapshot.linuxSlot || "b").toLowerCase();
  const aUpper = aSlot.toUpperCase();
  const lUpper = lSlot.toUpperCase();

  const checks = [
    {
      label: "Ubuntu 26.04 Release Image",
      ok: hasFedora,
      detail: assets.fedoraArchive?.name || (assets.rootImg ? "boot.img + root.img" : "Not selected in Step 1"),
      hasEye: false,
    },
    {
      label: "Zero-TWRP Provisioning Boot",
      ok: Boolean(assets.installerBootImg),
      detail: assets.installerBootImg?.name || "Optional (falls back to user/147147)",
      hasEye: false,
    },
    {
      label: "Safety PC Backup",
      ok: hasBackup,
      detail: backup ? `Verified in ${backup.dir}` : skipBackup ? "Skipped by user" : "Recommended in Step 2",
      hasEye: false,
    },
    {
      label: "Target Partition (linux)",
      ok: Boolean(probe?.hasLinux || !probe),
      detail: probe?.hasLinux ? `Ready (${probe.linuxDev})` : "Ensure linux exists (Step 3) before real flash",
      hasEye: false,
    },
    {
      label: "First-Boot Identity",
      ok: Boolean(config.username && config.password && config.hostname),
      detail: `${config.username}@${config.hostname} · pass: ${
        showPass ? config.password || "—" : "•".repeat(Math.max(4, config.password.length))
      } · ${config.timezone}`,
      hasEye: true,
    },
  ];

  return (
    <div className="space-y-4">
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-5 space-y-4">
        <div>
          <h3 className="text-sm font-semibold text-[#F3F4F6]">
            Pre-Flight Verification · Target Slot {lUpper}
          </h3>
          <p className="text-xs text-[#9CA3AF] mt-0.5">
            Flashes <code className="font-mono text-[#E5E7EB]">boot_{lSlot}</code> +{" "}
            <code className="font-mono text-[#E5E7EB]">linux</code>, clears{" "}
            <code className="font-mono text-[#E5E7EB]">dtbo_{lSlot}</code>, writes{" "}
            <code className="font-mono text-[#E5E7EB]">/etc/pipa-firstboot.env</code>, activates
            Slot {lUpper}, and boots Ubuntu Linux. Android Slot {aUpper} stays untouched.
          </p>
        </div>

        <div className="bg-[#0D0F13] border border-[#222630] rounded-lg divide-y divide-[#1F232C]">
          {checks.map((c) => (
            <div key={c.label} className="px-3.5 py-2.5 flex items-center justify-between gap-3">
              <div className="flex items-center gap-2.5 min-w-0">
                {c.ok ? (
                  <Check className="w-4 h-4 text-emerald-400 shrink-0" strokeWidth={2.25} />
                ) : (
                  <AlertCircle className="w-4 h-4 text-amber-400 shrink-0" />
                )}
                <div className="min-w-0">
                  <div className="text-xs font-medium text-[#F3F4F6]">{c.label}</div>
                  <div className="text-[11px] font-mono text-[#9CA3AF] truncate">{c.detail}</div>
                </div>
              </div>
              <div className="flex items-center gap-2.5 shrink-0">
                {c.hasEye && (
                  <button
                    type="button"
                    onClick={() => setShowPass((v) => !v)}
                    title={showPass ? "Hide password" : "Show password"}
                    aria-label="Toggle first-boot password visibility"
                    className="p-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer"
                  >
                    {showPass ? <EyeOff className="w-3.5 h-3.5" /> : <Eye className="w-3.5 h-3.5" />}
                  </button>
                )}
                <span className={`text-xs font-medium ${c.ok ? "text-emerald-400" : "text-amber-400"}`}>
                  {c.ok ? "Pass" : "Required"}
                </span>
              </div>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2.5 pt-1">
          <button
            type="button"
            onClick={() => onFlash(true)}
            disabled={busy}
            title="Preview flash commands with zero device writes"
            className="px-4 py-2 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-2 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            <Terminal className="w-3.5 h-3.5 text-[#9CA3AF]" />
            Dry Run
          </button>

          <button
            type="button"
            onClick={() => onFlash(false)}
            disabled={busy || !hasFedora}
            className="px-4 py-2 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-medium inline-flex items-center gap-2 transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
          >
            <Play className="w-3.5 h-3.5 fill-current" />
            Flash &amp; Boot Ubuntu Linux
          </button>
        </div>
      </section>

      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <h4 className="text-sm font-medium text-[#F3F4F6] flex items-center gap-2">
            <Smartphone className="w-4 h-4 text-emerald-400" />
            Android Switcher App
          </h4>
          <p className="text-xs text-[#9CA3AF] mt-0.5">
            {snapshot.mode === "adb"
              ? "Android ADB linked — install PipaDualBootSwitcher.apk for 1-tap switching from HyperOS."
              : "Boot Android with USB Debugging enabled to push PipaDualBootSwitcher.apk."}
          </p>
        </div>
        <button
          type="button"
          onClick={onInstallApk}
          disabled={busy || snapshot.mode !== "adb"}
          className="px-3.5 py-2 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-emerald-400 text-xs font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer shrink-0"
        >
          Install APK via ADB
        </button>
      </section>
    </div>
  );
}
