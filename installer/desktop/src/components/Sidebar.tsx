import { Check, HardDrive, RefreshCw, RotateCcw, ShieldCheck, SlidersHorizontal, Sparkles, Sun, UserCog, Zap } from "lucide-react";
import { DeviceSnapshot } from "../types";

export const STEPS = [
  { title: "Device & Release", sub: "USB link & Ubuntu archive", icon: Zap },
  { title: "Safety Backup", sub: "SHA-256 GPT, boot & dtbo", icon: ShieldCheck },
  { title: "Partition Studio", sub: "Android vs Ubuntu sizing", icon: HardDrive },
  { title: "Ubuntu Account", sub: "User, timezone & Wi-Fi", icon: UserCog },
  { title: "Flash & Boot", sub: "Provision & launch Linux", icon: Sparkles },
];

interface Props {
  currentStep: number;
  stepDone: boolean[];
  snapshot: DeviceSnapshot;
  busy: boolean;
  onSelectStep: (idx: number) => void;
  onScan: () => void;
  onRestoreAndroid: () => void;
  onFixBrightness: () => void;
  onOpenRecovery: () => void;
}

export function Sidebar({
  currentStep,
  stepDone,
  snapshot,
  busy,
  onSelectStep,
  onScan,
  onRestoreAndroid,
  onFixBrightness,
  onOpenRecovery,
}: Props) {
  const statusDotColor =
    snapshot.mode === "adb"
      ? "bg-[#2EA043]"
      : snapshot.mode === "fastboot" ||
        snapshot.mode === "installer" ||
        snapshot.mode === "fedora_os"
      ? "bg-[#2F81F7]"
      : snapshot.mode === "wrong_device"
      ? "bg-[#E5484D]"
      : snapshot.mode === "none"
      ? "bg-[#4B5563]"
      : "bg-amber-400";

  const statusTextColor =
    snapshot.mode === "adb"
      ? "text-emerald-400"
      : snapshot.mode === "fastboot" ||
        snapshot.mode === "installer" ||
        snapshot.mode === "fedora_os"
      ? "text-[#F3F4F6]"
      : snapshot.mode === "wrong_device"
      ? "text-[#E5484D]"
      : snapshot.mode === "none"
      ? "text-[#9CA3AF]"
      : "text-amber-400";

  return (
    <aside className="w-60 shrink-0 bg-[#0E1014] border-r border-[#1F232C] flex flex-col justify-between p-3">
      {/* Workflow Steps */}
      <div>
        <div className="px-1.5 pb-2 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-[10.5px] font-semibold uppercase tracking-[0.08em] text-[#7D8590]">
              Workflow
            </span>
            <span className="px-1.5 py-0.5 leading-none rounded-md bg-[#14171F] border border-[#222630] text-[10.5px] font-mono tabular-nums text-[#9CA3AF]">
              <span className={stepDone.some(Boolean) ? "text-emerald-400 font-semibold" : ""}>
                {stepDone.filter(Boolean).length}
              </span>
              <span className="text-[#4B5563]">/</span>
              {STEPS.length}
            </span>
          </div>

          <div className="grid grid-cols-5 gap-1" aria-hidden="true">
            {STEPS.map((st, idx) => {
              const active = idx === currentStep;
              const done = stepDone[idx];
              return (
                <div
                  key={st.title}
                  className={`h-[3px] rounded-full transition-all duration-200 ${
                    done
                      ? "bg-[#2EA043]"
                      : active
                      ? "bg-[#2F81F7]"
                      : "bg-[#1C2029]"
                  }`}
                />
              );
            })}
          </div>
        </div>

        <nav className="mt-1 space-y-1">
          {STEPS.map((st, idx) => {
            const active = idx === currentStep;
            const done = stepDone[idx];
            const StepIcon = st.icon;
            const isLast = idx === STEPS.length - 1;
            return (
              <div key={st.title} className="relative">
                {/* Vertical connector rail linking step nodes */}
                {!isLast && (
                  <span
                    aria-hidden="true"
                    className={`pointer-events-none absolute left-[22px] top-[37px] h-[30px] w-[1.5px] z-0 transition-colors ${
                      done ? "bg-[#2EA043]/45" : "bg-[#1F2430]"
                    }`}
                  />
                )}

                <button
                  type="button"
                  onClick={() => onSelectStep(idx)}
                  className={`group w-full text-left rounded-xl px-2.5 py-2 flex items-center gap-2.5 border transition-all duration-150 cursor-pointer relative z-10 ${
                    active
                      ? "bg-[#141A26] border-[#2F81F7]/50 text-[#F3F4F6] shadow-[0_2px_10px_rgba(47,129,247,0.12),inset_0_1px_0_rgba(255,255,255,0.04)]"
                      : "bg-transparent border-transparent hover:bg-[#141720] hover:border-[#222630] text-[#9CA3AF] hover:text-[#F3F4F6]"
                  }`}
                >
                  <span
                    className={`w-6 h-6 rounded-full border flex items-center justify-center shrink-0 text-[11px] font-mono font-semibold tabular-nums transition-all ${
                      done
                        ? "bg-[#112A1F] border-[#2EA043]/55 text-emerald-400"
                        : active
                        ? "bg-[#152542] border-[#2F81F7] text-[#60A5FA] shadow-[0_0_8px_rgba(47,129,247,0.35)]"
                        : "bg-[#12151C] border-[#262B36] text-[#6B7280] group-hover:border-[#3A4152] group-hover:text-[#D1D5DB]"
                    }`}
                  >
                    {done ? <Check className="w-3 h-3" strokeWidth={2.5} /> : idx + 1}
                  </span>

                  <div className="min-w-0 flex-1">
                    <div
                      className={`text-[12.5px] leading-tight truncate ${
                        active
                          ? "font-semibold text-[#F3F4F6]"
                          : done
                          ? "font-medium text-[#E5E7EB]"
                          : "font-medium text-[#9CA3AF] group-hover:text-[#F3F4F6]"
                      }`}
                    >
                      {st.title}
                    </div>
                    <div
                      className={`text-[10.5px] leading-tight mt-0.5 truncate ${
                        active ? "text-[#93C5FD]/80" : "text-[#6B7280]"
                      }`}
                    >
                      {st.sub}
                    </div>
                  </div>

                  <StepIcon
                    className={`w-3.5 h-3.5 shrink-0 transition-colors ${
                      active
                        ? "text-[#60A5FA]"
                        : done
                        ? "text-emerald-400/75"
                        : "text-[#374151] group-hover:text-[#6B7280]"
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </nav>
      </div>

      {/* Device Connection Summary */}
      <div className="panel-inset rounded-lg p-3 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-[#6B7280]">
            Device Connection
          </span>
          <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${statusDotColor}`} />
        </div>

        <div className="min-w-0">
          <div className={`text-xs font-medium leading-snug break-words ${statusTextColor}`}>
            {snapshot.headline}
          </div>
          <div className="text-[11px] text-[#6B7280] mt-0.5 leading-snug break-words">
            {snapshot.detail}
          </div>
        </div>

        <div className="pt-1 border-t border-[#1C2029] space-y-1">
          <button
            onClick={onScan}
            disabled={busy}
            className="w-full py-1.5 px-2.5 rounded-md bg-[#161922] hover:bg-[#1D212D] border border-[#222630] text-[11.5px] font-medium text-[#F3F4F6] flex items-center justify-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            <RefreshCw className="w-3 h-3 text-[#9CA3AF]" />
            Scan USB
          </button>

          {snapshot.mode === "adb" && (
            <button
              onClick={onFixBrightness}
              disabled={busy}
              className="w-full py-1.5 px-2.5 rounded-md bg-[#161922] hover:bg-[#1D212D] border border-[#222630] text-[11.5px] font-medium text-[#9CA3AF] hover:text-[#F3F4F6] flex items-center justify-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
            >
              <Sun className="w-3 h-3" />
              Reset Panel
            </button>
          )}

          {(() => {
            const androidSlotUpper = (snapshot.androidSlot || "a").toUpperCase();
            return (
              <button
                onClick={onRestoreAndroid}
                disabled={busy || snapshot.mode === "adb"}
                title={
                  snapshot.mode === "adb"
                    ? `Already in Android (Slot ${androidSlotUpper})`
                    : `Switch active boot slot back to Slot ${androidSlotUpper} (Android)`
                }
                className="w-full py-1.5 px-2.5 rounded-md bg-transparent hover:bg-[#161922] border border-[#1F232C] text-[11.5px] font-medium text-[#9CA3AF] hover:text-[#F3F4F6] flex items-center justify-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
              >
                <RotateCcw className="w-3 h-3 shrink-0" />
                <span className="truncate">
                  {snapshot.mode === "adb"
                    ? `Already in Android (Slot ${androidSlotUpper})`
                    : `Switch to Android (Slot ${androidSlotUpper})`}
                </span>
              </button>
            );
          })()}

          <button
            onClick={onOpenRecovery}
            disabled={busy}
            className="w-full py-1.5 px-2.5 rounded-md bg-[#161922] hover:bg-[#1D212D] border border-[#222630] text-[11.5px] font-medium text-[#9CA3AF] hover:text-[#F3F4F6] flex items-center justify-center gap-1.5 transition-colors disabled:opacity-45 disabled:cursor-not-allowed cursor-pointer"
          >
            <SlidersHorizontal className="w-3 h-3" />
            Recovery & Utilities...
          </button>
        </div>
      </div>
    </aside>
  );
}
