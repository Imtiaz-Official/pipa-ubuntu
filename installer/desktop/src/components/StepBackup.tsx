import { CheckCircle2, Cpu, HardDrive, ShieldCheck } from "lucide-react";
import { BackupSummary, ProbeInfo, formatBytes } from "../types";
import { StudioCheckbox } from "./StudioControls";

interface Props {
  probe: ProbeInfo | null;
  probePort: string | null;
  backup: BackupSummary | null;
  skipBackup: boolean;
  busy: boolean;
  hasInstallerBoot: boolean;
  androidSlot?: string;
  linuxSlot?: string;
  onToggleSkipBackup: (val: boolean) => void;
  onProbe: () => void;
  onRunBackup: () => void;
}

export function StepBackup({
  probe,
  probePort,
  backup,
  skipBackup,
  busy,
  hasInstallerBoot,
  androidSlot = "a",
  linuxSlot = "b",
  onToggleSkipBackup,
  onProbe,
  onRunBackup,
}: Props) {
  const aSlot = (androidSlot || "a").toLowerCase();
  const lSlot = (linuxSlot || (aSlot === "a" ? "b" : "a")).toLowerCase();
  const aUpper = aSlot.toUpperCase();
  const lUpper = lSlot.toUpperCase();

  return (
    <div className="space-y-4">
      {/* Step 2.1: Read-Only UFS Probe */}
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-[#F3F4F6] flex items-center gap-2">
              <Cpu className="w-4 h-4 text-[#2F81F7]" />
              1. Boot RAM Installer & Probe UFS
            </h3>
            <p className="text-xs text-[#9CA3AF] leading-relaxed">
              Verifies the Xiaomi Pad 6 target, boots the temporary RAM installer on Slot {lUpper}{" "}
              leaving Android Slot {aUpper} untouched, and reads the UFS partition table.
            </p>
          </div>
          <button
            onClick={onProbe}
            disabled={busy || (!hasInstallerBoot && !probePort)}
            className="px-4 py-2 rounded-lg bg-[#2F81F7] hover:bg-[#3B8BF9] text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <HardDrive className="w-3.5 h-3.5" />
            Connect & Probe Tablet
          </button>
        </div>

        {probe ? (
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg overflow-hidden">
            <div className="grid grid-cols-2 sm:grid-cols-4 divide-y sm:divide-y-0 sm:divide-x divide-[#1F232C] text-xs tabular-nums">
              <div className="p-3">
                <div className="text-[11px] font-medium text-[#6B7280]">USB Port</div>
                <div className="font-mono text-[#F3F4F6] font-medium mt-1">
                  {probePort || "COM"}
                </div>
              </div>
              <div className="p-3">
                <div className="text-[11px] font-medium text-[#6B7280]">Capacity</div>
                <div className="font-mono text-[#F3F4F6] font-medium mt-1">
                  {probe.diskGib.toFixed(2)} GiB
                </div>
              </div>
              <div className="p-3">
                <div className="text-[11px] font-medium text-[#6B7280]">Sector Size</div>
                <div className="font-mono text-[#F3F4F6] font-medium mt-1">
                  {probe.sectorBytes} B
                </div>
              </div>
              <div className="p-3">
                <div className="text-[11px] font-medium text-[#6B7280]">GPT Table</div>
                <div className="font-mono text-[#F3F4F6] font-medium mt-1">
                  {probe.sgdiskVerify} ({probe.partitions.length})
                </div>
              </div>
            </div>

            <div className="border-t border-[#1F232C] px-3 py-2 text-[11px] font-mono text-[#6B7280] flex flex-wrap gap-x-5 gap-y-1">
              <span>
                boot_{aSlot} (Android){" "}
                <span className="text-[#9CA3AF]">
                  {aSlot === "b" ? probe.bootBDev : probe.bootADev}
                </span>
              </span>
              <span>
                dtbo_{aSlot}{" "}
                <span className="text-[#9CA3AF]">
                  {aSlot === "b" ? probe.dtboBDev : probe.dtboADev}
                </span>
              </span>
              <span>
                boot_{lSlot} (Linux){" "}
                <span className="text-[#9CA3AF]">
                  {lSlot === "b" ? probe.bootBDev : probe.bootADev}
                </span>
              </span>
              <span>
                userdata <span className="text-[#9CA3AF]">{probe.userdataDev}</span>
              </span>
              <span>
                linux{" "}
                <span className={probe.hasLinux ? "text-[#3FB97C]" : "text-[#9CA3AF]"}>
                  {probe.hasLinux ? probe.linuxDev : "Not created"}
                </span>
              </span>
            </div>
          </div>
        ) : (
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg px-3.5 py-3 text-xs text-[#6B7280]">
            Awaiting hardware probe — connect Xiaomi Pad 6 and select Connect & Probe Tablet.
          </div>
        )}
      </section>

      {/* Step 2.2: SHA-256 Verified PC Backup */}
      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <h3 className="text-sm font-semibold text-[#F3F4F6] flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-[#1D7A4C]" />
              2. SHA-256 Partition Backup
            </h3>
            <p className="text-xs text-[#9CA3AF] leading-relaxed">
              Streams the partition table (<code className="font-mono text-[#E5E7EB]">gpt_sda.bin</code>), active Android boot (<code className="font-mono text-[#E5E7EB]">boot_{aSlot}.img</code>), and device tree overlay (<code className="font-mono text-[#E5E7EB]">dtbo_{aSlot}.img</code>) to your PC over CRC32-verified 4 KB chunks.
            </p>
          </div>
          <button
            onClick={onRunBackup}
            disabled={busy || (!hasInstallerBoot && !probePort)}
            className="px-4 py-2 rounded-lg bg-[#1D7A4C] hover:bg-[#228B57] text-white text-xs font-medium inline-flex items-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer shrink-0"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            Run Verified Backup
          </button>
        </div>

        <StudioCheckbox
          checked={skipBackup}
          onChange={onToggleSkipBackup}
          accent="emerald"
          label="I already have a verified backup saved from an earlier run"
        />

        {backup ? (
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg overflow-hidden">
            <div className="px-3.5 py-2.5 border-b border-[#1F232C] flex items-center gap-2 text-xs text-[#F3F4F6]">
              <CheckCircle2 className="w-4 h-4 text-[#1D7A4C] shrink-0" />
              <span>Verified backup saved in</span>
              <span className="font-mono text-[#9CA3AF] truncate" title={backup.dir}>
                {backup.dir}
              </span>
            </div>
            <table className="w-full text-left border-collapse text-[11px] font-mono tabular-nums">
              <thead>
                <tr className="border-b border-[#1F232C] text-[#6B7280] font-sans font-medium">
                  <th className="py-2 px-3.5">File</th>
                  <th className="py-2 px-3.5">Size</th>
                  <th className="py-2 px-3.5 text-right">SHA-256</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1F232C]">
                {backup.files.map((bf) => (
                  <tr key={bf.fileName}>
                    <td className="py-2 px-3.5 text-[#F3F4F6] font-medium">{bf.fileName}</td>
                    <td className="py-2 px-3.5 text-[#9CA3AF]">{formatBytes(bf.bytes)}</td>
                    <td className="py-2 px-3.5 text-right text-[#9CA3AF]" title={bf.sha256}>
                      {bf.sha256.slice(0, 16)}…
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg px-3.5 py-2.5 text-xs text-[#9CA3AF]">
            {skipBackup
              ? "Backup skipped by user confirmation."
              : `Recommended before any repartition or Slot ${lUpper} modification.`}
          </div>
        )}
      </section>
    </div>
  );
}
