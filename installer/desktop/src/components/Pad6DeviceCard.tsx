import { ShieldAlert } from "lucide-react";
import { DeviceSnapshot } from "../types";

interface Props {
  snapshot: DeviceSnapshot;
}

export function Pad6DeviceCard({ snapshot }: Props) {
  const isConnected =
    snapshot.mode === "adb" ||
    snapshot.mode === "fastboot" ||
    snapshot.mode === "installer" ||
    snapshot.mode === "fedora_os";
  const hasWarning =
    snapshot.mode === "wrong_device" ||
    snapshot.mode === "driver_issue" ||
    snapshot.mode === "adb_unauth" ||
    snapshot.mode === "adb_offline";

  const androidSlot = (snapshot.androidSlot || "a").toLowerCase();
  const linuxSlot = (snapshot.linuxSlot || (androidSlot === "a" ? "b" : "a")).toLowerCase();
  const fbSlot = snapshot.fastbootSlot.toLowerCase();

  const activeSlot =
    snapshot.mode === "fastboot" && (fbSlot === "a" || fbSlot === "b")
      ? fbSlot
      : snapshot.mode === "adb"
      ? androidSlot
      : snapshot.mode === "installer" || snapshot.mode === "fedora_os"
      ? linuxSlot
      : fbSlot === "a" || fbSlot === "b"
      ? fbSlot
      : null;

  const slotAHighlight = activeSlot === "a";
  const slotBHighlight = activeSlot === "b";

  const slotMeta = (slot: "a" | "b") => {
    const isAndroid = androidSlot === slot;
    return isAndroid
      ? {
          isAndroid: true,
          roleLabel: "Android",
          osTitle: "HyperOS",
          osSub: "Android",
          bgHex: "#10B981",
          bgActiveOpacity: 0.08,
          accentHex: "#34D399",
          barActiveOpacity: 0.55,
          dotClass: "bg-emerald-400",
          textClass: "text-emerald-400",
        }
      : {
          isAndroid: false,
          roleLabel: "Linux",
          osTitle: "Ubuntu 26.04",
          osSub: "Desktop",
          bgHex: "#2F81F7",
          bgActiveOpacity: 0.1,
          accentHex: "#2F81F7",
          barActiveOpacity: 0.7,
          dotClass: "bg-[#2F81F7]",
          textClass: "text-[#60A5FA]",
        };
  };

  const slotAMeta = slotMeta("a");
  const slotBMeta = slotMeta("b");

  const activeSerial = snapshot.adbSerial || snapshot.fastbootSerial || snapshot.serialPort || "—";

  const statusLabel = isConnected
    ? "Verified"
    : snapshot.mode === "wrong_device"
    ? "Mismatch"
    : hasWarning
    ? "Attention"
    : "Offline";

  const statusDotClass = isConnected
    ? "bg-emerald-400"
    : hasWarning
    ? "bg-amber-400"
    : "bg-[#6B7280]";

  const statusTextClass = isConnected
    ? "text-emerald-400"
    : hasWarning
    ? "text-amber-400"
    : "text-[#9CA3AF]";

  return (
    <div className="bg-[#13161C] border border-[#222630] rounded-xl p-5">
      <div className="flex flex-col md:flex-row items-center gap-6">
        {/* Precision SVG Schematic of Landscape Xiaomi Pad 6 */}
        <div className="shrink-0 flex items-center justify-center">
          <svg
            viewBox="0 0 220 144"
            className="w-[220px] h-[144px] block"
            role="img"
            aria-label="Xiaomi Pad 6 dual-boot schematic"
          >
            <defs>
              <linearGradient id="pad6-frame-grad" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stopColor="#9CA3AF" />
                <stop offset="50%" stopColor="#6B7280" />
                <stop offset="100%" stopColor="#4B5563" />
              </linearGradient>
            </defs>

            {/* Landscape Volume Keys (top-left edge) & Power Key (upper-left side) */}
            <rect x="24" y="3" width="12" height="1.2" rx="0.6" fill="#4B5563" />
            <rect x="39" y="3" width="12" height="1.2" rx="0.6" fill="#4B5563" />
            <rect x="5" y="18" width="1.2" height="11" rx="0.6" fill="#4B5563" />

            {/* Anodized Aluminum Unibody Frame */}
            <rect
              x="6"
              y="4"
              width="208"
              height="126"
              rx="11"
              fill="#151820"
              stroke="url(#pad6-frame-grad)"
              strokeWidth="1.25"
            />

            {/* Inner Glass Bezel */}
            <rect
              x="10.5"
              y="8.5"
              width="199"
              height="117"
              rx="8"
              fill="#07090D"
              stroke="#1C2029"
              strokeWidth="0.75"
            />

            {/* Landscape Front Camera Dot */}
            <circle cx="110" cy="11.5" r="1.35" fill="#2D3340" />
            <circle cx="110" cy="11.5" r="0.5" fill="#4B5563" />

            {/* Obsidian Display Panel */}
            <rect
              x="15"
              y="15"
              width="190"
              height="106"
              rx="5"
              fill="#0B0D12"
              stroke="#1C2029"
              strokeWidth="0.75"
            />

            {/* Slot A Half (Dynamic OS) */}
            <rect
              x="16"
              y="16"
              width="93.5"
              height="104"
              rx="4"
              fill={slotAMeta.bgHex}
              fillOpacity={slotAHighlight ? slotAMeta.bgActiveOpacity : 0.015}
            />
            <circle
              cx="25"
              cy="26.5"
              r="2.2"
              fill={slotAHighlight ? slotAMeta.accentHex : "#374151"}
            />
            <text
              x="31.5"
              y="29"
              fill={slotAHighlight ? "#9CA3AF" : "#6B7280"}
              fontSize="7.5"
              fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              letterSpacing="0.5"
            >
              SLOT A
            </text>
            <rect
              x="23"
              y="62"
              width="42"
              height="2"
              rx="1"
              fill={slotAHighlight ? slotAMeta.accentHex : "#1F232C"}
              fillOpacity={slotAHighlight ? slotAMeta.barActiveOpacity : 1}
            />
            <rect x="23" y="67.5" width="26" height="2" rx="1" fill="#1F232C" />
            <text
              x="23"
              y="98"
              fill={slotAHighlight ? "#F3F4F6" : "#9CA3AF"}
              fontSize="10"
              fontWeight="600"
              fontFamily="system-ui, -apple-system, sans-serif"
            >
              {slotAMeta.osTitle}
            </text>
            <text
              x="23"
              y="109"
              fill="#6B7280"
              fontSize="7.5"
              fontFamily="system-ui, -apple-system, sans-serif"
            >
              {slotAMeta.osSub}
            </text>

            {/* Center Dual-Boot Hairline Divider */}
            <line x1="110" y1="21" x2="110" y2="115" stroke="#1F232C" strokeWidth="1" />

            {/* Slot B Half (Dynamic OS) */}
            <rect
              x="110.5"
              y="16"
              width="93.5"
              height="104"
              rx="4"
              fill={slotBMeta.bgHex}
              fillOpacity={slotBHighlight ? slotBMeta.bgActiveOpacity : 0.015}
            />
            <circle
              cx="195"
              cy="26.5"
              r="2.2"
              fill={slotBHighlight ? slotBMeta.accentHex : "#374151"}
            />
            <text
              x="188.5"
              y="29"
              textAnchor="end"
              fill={slotBHighlight ? "#9CA3AF" : "#6B7280"}
              fontSize="7.5"
              fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              letterSpacing="0.5"
            >
              SLOT B
            </text>
            <rect
              x="155"
              y="62"
              width="42"
              height="2"
              rx="1"
              fill={slotBHighlight ? slotBMeta.accentHex : "#1F232C"}
              fillOpacity={slotBHighlight ? slotBMeta.barActiveOpacity : 1}
            />
            <rect x="171" y="67.5" width="26" height="2" rx="1" fill="#1F232C" />
            <text
              x="197"
              y="98"
              textAnchor="end"
              fill={slotBHighlight ? "#F3F4F6" : "#9CA3AF"}
              fontSize="10"
              fontWeight="600"
              fontFamily="system-ui, -apple-system, sans-serif"
            >
              {slotBMeta.osTitle}
            </text>
            <text
              x="197"
              y="109"
              textAnchor="end"
              fill="#6B7280"
              fontSize="7.5"
              fontFamily="system-ui, -apple-system, sans-serif"
            >
              {slotBMeta.osSub}
            </text>

            {/* Bottom USB-C Port Recess & Plug Indicator */}
            <rect x="102" y="129.5" width="16" height="1.5" rx="0.75" fill="#374151" />
            {isConnected ? (
              <g>
                <rect
                  x="103.5"
                  y="131.5"
                  width="13"
                  height="6"
                  rx="1.5"
                  fill="#191D26"
                  stroke="#2F81F7"
                  strokeWidth="1"
                />
                <line x1="110" y1="137.5" x2="110" y2="144" stroke="#2F81F7" strokeWidth="1.5" />
              </g>
            ) : (
              <g>
                <rect
                  x="104.5"
                  y="132"
                  width="11"
                  height="4.5"
                  rx="1"
                  fill="none"
                  stroke="#282E3B"
                  strokeWidth="0.75"
                  strokeDasharray="2 1.5"
                />
              </g>
            )}
          </svg>
        </div>

        {/* Right Hardware Spec Deck */}
        <div className="flex-1 min-w-0 w-full space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="text-[15px] font-semibold tracking-tight text-[#F3F4F6]">
                  {snapshot.headline}
                </h2>
                {snapshot.mode === "wrong_device" && (
                  <ShieldAlert className="w-4 h-4 text-rose-400 shrink-0" />
                )}
              </div>
              <p className="text-xs text-[#9CA3AF] mt-0.5">{snapshot.detail}</p>
            </div>

            <div className="inline-flex items-center gap-1.5 text-xs font-medium shrink-0 pt-0.5">
              <span className={`w-1.5 h-1.5 rounded-full ${statusDotClass}`} />
              <span className={statusTextClass}>{statusLabel}</span>
            </div>
          </div>

          {/* 3-Column Key-Value Spec Bar + Dynamic Slot Telemetry Strip */}
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg overflow-hidden">
            <div className="grid grid-cols-1 sm:grid-cols-3 divide-y sm:divide-y-0 sm:divide-x divide-[#1F232C]">
              <div className="px-3 py-2">
                <div className="text-[11px] text-[#6B7280]">Hardware</div>
                <div className="text-xs font-mono font-medium text-[#F3F4F6] mt-0.5 truncate">
                  SM8250 · pipa
                </div>
              </div>

              <div className="px-3 py-2">
                <div className="text-[11px] text-[#6B7280]">Transport</div>
                <div
                  className="text-xs font-mono font-medium text-[#F3F4F6] mt-0.5 truncate tabular-nums"
                  title={activeSerial}
                >
                  {activeSerial}
                </div>
              </div>

              <div className="px-3 py-2">
                <div className="text-[11px] text-[#6B7280]">Battery</div>
                <div className="text-xs font-mono font-medium text-[#F3F4F6] mt-0.5 tabular-nums">
                  {snapshot.batteryPct !== null ? `${snapshot.batteryPct}%` : isConnected ? "OK" : "—"}
                </div>
              </div>
            </div>

            <div className="border-t border-[#1F232C] px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex flex-wrap items-center gap-3 font-mono">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      slotAHighlight ? slotAMeta.dotClass : "bg-[#374151]"
                    }`}
                  />
                  <span className={slotAHighlight ? "text-[#F3F4F6] font-medium" : "text-[#9CA3AF]"}>
                    Slot A
                  </span>
                  <span className={slotAMeta.textClass}>{slotAMeta.roleLabel}</span>
                </span>
                <span className="text-[#282E3B]">|</span>
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      slotBHighlight ? slotBMeta.dotClass : "bg-[#374151]"
                    }`}
                  />
                  <span className={slotBHighlight ? "text-[#F3F4F6] font-medium" : "text-[#9CA3AF]"}>
                    Slot B
                  </span>
                  <span className={slotBMeta.textClass}>{slotBMeta.roleLabel}</span>
                </span>
              </div>
              <span className="text-[10.5px] font-mono text-[#6B7280] flex items-center gap-2">
                {(() => {
                  const st = snapshot.dualbootStatus || "unknown";
                  if (st === "booted_linux") {
                    return (
                      <span className="px-1.5 py-0.5 rounded bg-[#2F81F7]/15 text-[#93C5FD] border border-[#2F81F7]/30">
                        Dual-Boot · Active (Ubuntu)
                      </span>
                    );
                  }
                  if (st === "installed") {
                    return (
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                        Dual-Boot · Installed
                        {snapshot.linuxSizeGib ? ` (${snapshot.linuxSizeGib.toFixed(0)} GiB)` : ""}
                      </span>
                    );
                  }
                  if (st === "not_installed") {
                    return (
                      <span className="px-1.5 py-0.5 rounded bg-[#191D26] text-[#9CA3AF] border border-[#282E3B]">
                        Single OS · Stock Android
                      </span>
                    );
                  }
                  return null;
                })()}
                <span>slot: {snapshot.slotSource || "default"}</span>
              </span>
            </div>
          </div>

          {/* Quiet 1-Line Guidance Strip */}
          <div className="bg-[#0D0F13] border border-[#1C2029] rounded-lg px-3 py-2 text-xs text-[#9CA3AF] flex items-center gap-2">
            <span
              className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                isConnected ? "bg-[#2F81F7]" : hasWarning ? "bg-amber-400" : "bg-[#6B7280]"
              }`}
            />
            <span className="truncate" title={snapshot.hint}>
              {snapshot.hint}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
