import { AlertTriangle, CheckCircle2, Lock, Minus, Plus, TableProperties, Unlock } from "lucide-react";
import { useEffect, useState } from "react";
import { ProbeInfo, RepartitionPlan } from "../types";
import { StudioCheckbox } from "./StudioControls";

interface Props {
  probe: ProbeInfo | null;
  plan: RepartitionPlan | null;
  planError: string | null;
  fedoraGib: number;
  maxFedoraGib: number;
  includeEsp: boolean;
  skipRepart: boolean;
  busy: boolean;
  hasBackup: boolean;
  onChangeFedoraGib: (gib: number) => void;
  onToggleEsp: (val: boolean) => void;
  onToggleSkipRepart: (val: boolean) => void;
  onExecuteRepartition: (confirmToken: string) => void;
  onInspectGpt: () => void;
}

export function StepStorage({
  probe,
  plan,
  planError,
  fedoraGib,
  maxFedoraGib,
  includeEsp,
  skipRepart,
  busy,
  hasBackup,
  onChangeFedoraGib,
  onToggleEsp,
  onToggleSkipRepart,
  onExecuteRepartition,
  onInspectGpt,
}: Props) {
  const [confirmText, setConfirmText] = useState("");
  const clampedMax = Math.max(25, maxFedoraGib);
  const clampedFedora = Math.min(fedoraGib, clampedMax);
  const [sizeInput, setSizeInput] = useState(String(clampedFedora));

  useEffect(() => {
    setSizeInput(String(Math.min(fedoraGib, Math.max(25, maxFedoraGib))));
  }, [fedoraGib, maxFedoraGib]);

  const commitSizeInput = () => {
    const parsed = Math.round(Number(sizeInput));
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setSizeInput(String(clampedFedora));
      return;
    }
    const clamped = Math.max(24, Math.min(clampedMax, parsed));
    onChangeFedoraGib(clamped);
    setSizeInput(String(clamped));
  };

  const previewTotal = 216.0;
  const espGib = includeEsp ? 0.125 : 0;
  const displayAndroid = skipRepart
    ? null
    : plan
    ? plan.androidGib
    : Math.max(24, previewTotal - fedoraGib - espGib);
  const displayFedora = skipRepart ? null : plan ? plan.fedoraGib : fedoraGib;
  const sumGib = (displayAndroid || 1) + espGib + (displayFedora || 0);
  const androidPct = displayAndroid ? (displayAndroid / sumGib) * 100 : 100;
  const espPct = !skipRepart && includeEsp ? Math.max(1.5, (espGib / sumGib) * 100) : 0;
  const fedoraPct = Math.max(0, 100 - androidPct - espPct);
  const sliderPct =
    clampedMax > 24 ? Math.max(0, Math.min(100, ((clampedFedora - 24) / (clampedMax - 24)) * 100)) : 0;
  const isCustomPreset = ![32, 48, 64, 96, 128].includes(clampedFedora);
  const confirmReady = confirmText.trim() === "REPARTITION";
  const repartGuardReason = !probe
    ? "Probe tablet in Step 2 first"
    : !hasBackup
    ? "Run or confirm backup in Step 2 first"
    : !confirmReady
    ? "Type REPARTITION to unlock"
    : "Execute UFS repartition";

  return (
    <div className="space-y-4">
      {probe?.hasLinux && (
        <div className="bg-[#13161C] border border-[#1E6F4E] rounded-xl px-4 py-3 flex items-center gap-3">
          <CheckCircle2 className="w-4 h-4 text-[#1E6F4E] shrink-0" />
          <div className="text-xs text-[#F3F4F6]">
            <span className="font-semibold">Existing linux partition detected.</span>{" "}
            <span className="text-[#9CA3AF]">
              Safe Update Mode is enabled — repartitioning is skipped so Android data remains intact.
            </span>
          </div>
        </div>
      )}

      <section className="bg-[#13161C] border border-[#222630] rounded-xl p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-[#F3F4F6]">UFS Partition Split</h3>
            <p className="text-xs text-[#9CA3AF] mt-0.5">
              4096-byte UFS LBA arithmetic · 1 MiB aligned · preserves rescue partition 33.
            </p>
          </div>
          <div className="flex items-center gap-2">
            {probe && (
              <button
                type="button"
                onClick={onInspectGpt}
                className="px-2.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] inline-flex items-center gap-1.5 transition-colors cursor-pointer"
              >
                <TableProperties className="w-3.5 h-3.5 text-[#9CA3AF]" />
                Inspect GPT ({probe.partitions.length})
              </button>
            )}
            <div className="bg-[#0D0F13] border border-[#1C2029] px-3 py-1.5 rounded-lg">
              <StudioCheckbox
                checked={skipRepart}
                onChange={onToggleSkipRepart}
                accent="emerald"
                label="Skip Repartitioning"
              />
            </div>
          </div>
        </div>

        {/* Unified Partition Allocation Header */}
        <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg grid grid-cols-1 sm:grid-cols-3 divide-y sm:divide-y-0 sm:divide-x divide-[#1F232C] tabular-nums">
          <div className="px-3.5 py-2.5 flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-xs text-[#9CA3AF]">
              <span className="w-2.5 h-2.5 rounded-full bg-[#1E6F4E] shrink-0" />
              Android userdata
            </span>
            <span className="font-mono text-xs font-medium text-[#F3F4F6]">
              {skipRepart
                ? "Untouched"
                : displayAndroid !== null
                ? `${plan ? "" : "~"}${displayAndroid.toFixed(1)} GiB`
                : "--"}
            </span>
          </div>
          <div className="px-3.5 py-2.5 flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-xs text-[#9CA3AF]">
              <span className="w-2.5 h-2.5 rounded-full bg-[#C27803] shrink-0" />
              EFI esp
            </span>
            <span className="font-mono text-xs font-medium text-[#F3F4F6]">
              {skipRepart ? "Untouched" : includeEsp ? "128 MiB" : "Disabled"}
            </span>
          </div>
          <div className="px-3.5 py-2.5 flex items-center justify-between gap-2">
            <span className="flex items-center gap-2 text-xs text-[#9CA3AF]">
              <span className="w-2.5 h-2.5 rounded-full bg-[#2563EB] shrink-0" />
              Ubuntu Linux
            </span>
            <span className="font-mono text-xs font-medium text-[#F3F4F6]">
              {skipRepart
                ? "Existing"
                : displayFedora !== null
                ? `${displayFedora.toFixed(1)} GiB`
                : "--"}
            </span>
          </div>
        </div>

        {/* Disk Utility-style Allocation Bar */}
        <div className="h-8 rounded-lg bg-[#0D0F13] border border-[#262B36] overflow-hidden flex text-xs font-medium tabular-nums">
          {skipRepart ? (
            <div className="w-full bg-[#13221C] text-[#D1FAE5] flex items-center justify-center px-3 truncate">
              Safe Mode — Existing Partitions Preserved
            </div>
          ) : (
            <>
              <div
                style={{ width: `${androidPct}%` }}
                title={`Android userdata · ${displayAndroid?.toFixed(1)} GiB`}
                className="bg-[#1E6F4E] text-white flex items-center justify-center transition-all duration-150 truncate px-1.5"
              >
                {androidPct > 15
                  ? `Android · ${displayAndroid?.toFixed(1)} GiB`
                  : androidPct > 6
                  ? `${Math.round(displayAndroid ?? 0)}G`
                  : ""}
              </div>
              {espPct > 0 && (
                <div
                  style={{ width: `${espPct}%` }}
                  title="128 MiB FAT32 ESP"
                  className="bg-[#C27803] transition-all duration-150"
                />
              )}
              <div
                style={{ width: `${fedoraPct}%` }}
                title={`Ubuntu Linux · ${displayFedora?.toFixed(1)} GiB`}
                className="bg-[#2563EB] text-white flex items-center justify-center transition-all duration-150 truncate px-1.5"
              >
                {fedoraPct > 15
                  ? `Linux · ${displayFedora?.toFixed(1)} GiB`
                  : fedoraPct > 6
                  ? `${Math.round(displayFedora ?? 0)}G`
                  : ""}
              </div>
            </>
          )}
        </div>

        {/* Scrubber & Presets */}
        <div className="space-y-3">
          <div className="flex items-center gap-4">
            <span className="text-xs font-medium text-[#9CA3AF] shrink-0">Linux Partition Size:</span>
            <input
              type="range"
              min={24}
              max={clampedMax}
              value={clampedFedora}
              disabled={skipRepart}
              onChange={(e) => onChangeFedoraGib(Number(e.target.value))}
              style={{
                background: skipRepart
                  ? "#1F232C"
                  : `linear-gradient(to right, #2f81f7 ${sliderPct}%, #252a35 ${sliderPct}%)`,
              }}
              className="pipa-range flex-1 cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            />
            <div className="flex items-center gap-1.5 shrink-0">
              <span className="text-[11px] text-[#6B7280] select-none hidden sm:inline">Size:</span>
              <div
                className={`inline-flex items-center rounded-lg border transition-all focus-within:border-[#2F81F7] focus-within:ring-1 focus-within:ring-[#2F81F7]/40 overflow-hidden ${
                  isCustomPreset && !skipRepart
                    ? "bg-[#2F81F7]/10 border-[#2F81F7]/50"
                    : "bg-[#090C11] border-[#343C4D] hover:border-[#4B5563]"
                }`}
              >
                <button
                  type="button"
                  disabled={skipRepart || clampedFedora <= 24}
                  onClick={() => onChangeFedoraGib(Math.max(24, clampedFedora - 1))}
                  title="Decrease by 1 GiB"
                  aria-label="Decrease Linux size by 1 GiB"
                  className="px-1.5 py-1 text-[#9CA3AF] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
                >
                  <Minus className="w-3 h-3" />
                </button>
                <input
                  type="text"
                  inputMode="numeric"
                  pattern="[0-9]*"
                  maxLength={3}
                  title={`Type any custom Linux size in GiB (24–${clampedMax})`}
                  aria-label="Custom Linux Partition Size in GiB"
                  disabled={skipRepart}
                  value={sizeInput}
                  onFocus={(e) => e.currentTarget.select()}
                  onChange={(e) => {
                    const digits = e.target.value.replace(/[^0-9]/g, "");
                    setSizeInput(digits);
                    const n = Number(digits);
                    if (digits && n >= 24 && n <= clampedMax) {
                      onChangeFedoraGib(n);
                    }
                  }}
                  onBlur={commitSizeInput}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      commitSizeInput();
                      (e.target as HTMLInputElement).blur();
                    }
                  }}
                  className="w-10 bg-transparent text-center font-mono text-xs font-semibold text-[#F3F4F6] focus:outline-none tabular-nums cursor-text py-1 disabled:opacity-40 disabled:cursor-not-allowed"
                />
                <button
                  type="button"
                  disabled={skipRepart || clampedFedora >= clampedMax}
                  onClick={() => onChangeFedoraGib(Math.min(clampedMax, clampedFedora + 1))}
                  title="Increase by 1 GiB"
                  aria-label="Increase Linux size by 1 GiB"
                  className="px-1.5 py-1 text-[#9CA3AF] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
                >
                  <Plus className="w-3 h-3" />
                </button>
              </div>
              <span className="text-xs font-mono text-[#9CA3AF] select-none">GiB</span>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {[32, 48, 64, 96, 128].map((sz) => (
                <button
                  key={sz}
                  disabled={skipRepart || sz > maxFedoraGib}
                  onClick={() => onChangeFedoraGib(sz)}
                  className={`px-2.5 py-1 rounded-lg text-xs font-mono border transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
                    fedoraGib === sz && !skipRepart
                      ? "bg-[#2F81F7]/15 border-[#2F81F7]/60 text-[#F3F4F6] font-medium"
                      : "bg-[#191D26] hover:bg-[#212632] border-[#282E3B] text-[#E5E7EB]"
                  }`}
                >
                  {sz}G
                </button>
              ))}
              {!skipRepart && clampedFedora < 32 && (
                <span className="text-[11px] text-amber-400/90 ml-1.5">
                  Tight for GNOME + apps (48G+ recommended)
                </span>
              )}
            </div>
            <StudioCheckbox
              checked={includeEsp}
              disabled={skipRepart}
              onChange={onToggleEsp}
              label="Include 128 MiB FAT32 ESP (U-Boot)"
            />
          </div>
        </div>

        {/* 4-Column GPT Sector Map Table */}
        <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg overflow-hidden">
          {skipRepart ? (
            <div className="px-3.5 py-2.5 text-xs text-[#9CA3AF]">
              Repartition skipped: Android userdata and current partition layout will not be modified.
            </div>
          ) : planError ? (
            <div className="px-3.5 py-2.5 text-xs text-[#FCA5A5]">
              {planError}
            </div>
          ) : plan ? (
            <table className="w-full text-left border-collapse text-[11px] font-mono tabular-nums">
              <thead>
                <tr className="border-b border-[#1F232C] text-[#6B7280] font-sans font-medium">
                  <th className="py-2 px-3.5">Partition</th>
                  <th className="py-2 px-3.5">GPT #</th>
                  <th className="py-2 px-3.5">LBA Range</th>
                  <th className="py-2 px-3.5 text-right">Allocation</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1F232C]">
                <tr>
                  <td className="py-2 px-3.5 text-[#F3F4F6] font-medium">userdata</td>
                  <td className="py-2 px-3.5 text-[#9CA3AF]">#{plan.userdataNum}</td>
                  <td className="py-2 px-3.5 text-[#9CA3AF]">
                    {plan.userdataStartLba}..{plan.userdataEndLba}
                  </td>
                  <td className="py-2 px-3.5 text-right text-[#F3F4F6]">
                    {plan.androidGib.toFixed(2)} GiB
                  </td>
                </tr>
                {plan.includeEsp && (
                  <tr>
                    <td className="py-2 px-3.5 text-[#F3F4F6] font-medium">esp</td>
                    <td className="py-2 px-3.5 text-[#9CA3AF]">#{plan.espNum}</td>
                    <td className="py-2 px-3.5 text-[#9CA3AF]">
                      {plan.espStartLba}..{plan.espEndLba}
                    </td>
                    <td className="py-2 px-3.5 text-right text-[#F3F4F6]">
                      {plan.espMib} MiB
                    </td>
                  </tr>
                )}
                <tr>
                  <td className="py-2 px-3.5 text-[#F3F4F6] font-medium">linux</td>
                  <td className="py-2 px-3.5 text-[#9CA3AF]">#{plan.linuxNum}</td>
                  <td className="py-2 px-3.5 text-[#9CA3AF]">
                    {plan.linuxStartLba}..{plan.linuxEndLba}
                  </td>
                  <td className="py-2 px-3.5 text-right text-[#F3F4F6]">
                    {plan.fedoraGib.toFixed(2)} GiB
                  </td>
                </tr>
              </tbody>
            </table>
          ) : (
            <div className="px-3.5 py-2.5 text-xs text-[#6B7280]">
              Preview mode — probe tablet in Step 2 for exact hardware UFS LBA sectors.
            </div>
          )}
        </div>
      </section>

      {/* Destructive Confirmation Strip */}
      {!skipRepart && (
        <section className="rounded-xl bg-[#1A1114] border border-[#4A1D24] p-4 space-y-3">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 text-[#F87171] shrink-0 mt-0.5" />
            <div className="text-xs text-[#FCA5A5] leading-relaxed">
              <span className="font-semibold text-[#FEE2E2]">
                First-time repartition wipes Android userdata once.
              </span>{" "}
              Back up personal data and complete the Step 2 PC backup before executing.
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="text-xs text-[#9CA3AF] flex items-center gap-1.5">
                {confirmReady ? (
                  <Unlock className="w-3.5 h-3.5 text-emerald-400" />
                ) : (
                  <Lock className="w-3.5 h-3.5 text-[#F87171]" />
                )}
                Type <span className="font-mono text-[#FCA5A5] font-semibold">REPARTITION</span>:
              </span>
              <input
                type="text"
                value={confirmText}
                onChange={(e) => setConfirmText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !busy && confirmReady && probe && hasBackup) {
                    onExecuteRepartition(confirmText);
                  }
                }}
                placeholder="Enter REPARTITION"
                className={`w-40 rounded-lg px-3 py-1.5 text-xs font-mono bg-[#0D0F13] border text-[#F3F4F6] placeholder:text-[#4B5563] focus:outline-none transition-colors ${
                  confirmReady
                    ? "border-[#2EA043] ring-1 ring-[#2EA043]/30"
                    : "border-[#4A1D24] focus:border-[#EF4444]"
                }`}
              />
              <button
                disabled={busy || !confirmReady || !probe || !hasBackup}
                title={repartGuardReason}
                onClick={() => onExecuteRepartition(confirmText)}
                className="px-4 py-1.5 rounded-lg bg-[#B91C1C] hover:bg-[#DC2626] border border-[#EF4444]/40 text-white text-xs font-medium transition-colors disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
              >
                Execute Repartition
              </button>
            </div>
            {(!probe || !hasBackup) && (
              <span className="text-[11px] text-[#FCA5A5]/75">
                {!probe ? "Requires Step 2 Probe" : "Requires Step 2 Backup"}
              </span>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
