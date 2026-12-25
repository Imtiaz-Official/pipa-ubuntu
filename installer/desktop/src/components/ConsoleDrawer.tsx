import { Check, ChevronDown, ChevronUp, Copy, Terminal, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { LogEvent } from "../types";

interface Props {
  logs: LogEvent[];
  visible: boolean;
  onToggle: () => void;
  onClear: () => void;
  onCopy: () => void;
}

export function ConsoleDrawer({ logs, visible, onToggle, onClear, onCopy }: Props) {
  const endRef = useRef<HTMLDivElement>(null);
  const [heightPx, setHeightPx] = useState(120);
  const [dragging, setDragging] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (visible) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [logs.length, visible]);

  const handleCopyClick = () => {
    if (logs.length === 0) return;
    onCopy();
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const startResize = (e: React.MouseEvent) => {
    if (!visible) return;
    e.preventDefault();
    const startY = e.clientY;
    const startH = heightPx;
    setDragging(true);

    const onMove = (ev: MouseEvent) => {
      const next = Math.max(72, Math.min(440, startH + (startY - ev.clientY)));
      setHeightPx(next);
    };
    const onUp = () => {
      setDragging(false);
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const levelMeta = (lvl: string) => {
    switch (lvl.toUpperCase()) {
      case "OK":
        return { label: "OK", color: "text-[#34D399]" };
      case "WARN":
        return { label: "WARN", color: "text-[#FBBF24]" };
      case "ERR":
        return { label: "ERR", color: "text-[#F87171]" };
      default:
        return { label: "INFO", color: "text-[#6B7280]" };
    }
  };

  const latestLog = logs.length > 0 ? logs[logs.length - 1] : null;
  const latestMeta = latestLog ? levelMeta(latestLog.level) : null;

  return (
    <div className="shrink-0 bg-[#090B0E] relative">
      {/* Integrated Top-Border Drag-to-Resize Handle */}
      {visible && (
        <div
          onMouseDown={startResize}
          title="Drag vertically to resize log drawer"
          className={`absolute top-0 left-0 right-0 h-1.5 z-10 cursor-ns-resize transition-colors flex items-center justify-center group ${
            dragging ? "bg-[#2F81F7]/30" : "hover:bg-[#2F81F7]/20"
          }`}
        >
          <span
            className={`w-10 h-0.5 rounded-full transition-colors ${
              dragging ? "bg-[#2F81F7]" : "bg-transparent group-hover:bg-[#4B5563]"
            }`}
          />
        </div>
      )}

      <div
        className={`h-7 px-5 flex items-center justify-between gap-3 bg-[#0E1014] border-t border-[#1F232C] ${
          visible ? "border-b border-[#1F232C]" : ""
        }`}
      >
        <button
          type="button"
          onClick={onToggle}
          title={visible ? "Collapse telemetry log" : "Expand telemetry log"}
          className="flex items-center gap-2 min-w-0 flex-1 text-left text-[11px] font-medium text-[#9CA3AF] hover:text-[#F3F4F6] transition-colors cursor-pointer"
        >
          {visible ? (
            <ChevronDown className="w-3.5 h-3.5 text-[#6B7280] shrink-0" />
          ) : (
            <ChevronUp className="w-3.5 h-3.5 text-[#6B7280] shrink-0" />
          )}
          <Terminal className="w-3 h-3 text-[#6B7280] shrink-0" />
          <span className="text-[#D1D5DB] shrink-0">Telemetry</span>
          <span className="px-1.5 py-0.5 leading-none rounded bg-[#161922] border border-[#222630] text-[10px] font-mono tabular-nums text-[#9CA3AF] shrink-0">
            {logs.length}
          </span>
          {!visible && latestLog && latestMeta && (
            <span className="flex items-center gap-1.5 min-w-0 pl-1.5 border-l border-[#1F232C] font-mono text-[10.5px]">
              <span className={`font-semibold shrink-0 ${latestMeta.color}`}>{latestMeta.label}</span>
              <span className="text-[#9CA3AF] truncate">{latestLog.message}</span>
            </span>
          )}
          {!visible && !latestLog && (
            <span className="text-[10.5px] font-mono text-[#525866] truncate pl-1.5 border-l border-[#1F232C]">
              Awaiting USB events...
            </span>
          )}
        </button>

        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            disabled={logs.length === 0}
            onClick={onClear}
            className="px-2 py-0.5 rounded text-[11px] text-[#9CA3AF] hover:text-[#F3F4F6] hover:bg-[#1A1E26] inline-flex items-center gap-1 transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
          >
            <Trash2 className="w-3 h-3" />
            Clear
          </button>
          <button
            type="button"
            disabled={logs.length === 0}
            onClick={handleCopyClick}
            className="px-2 py-0.5 rounded text-[11px] text-[#9CA3AF] hover:text-[#F3F4F6] hover:bg-[#1A1E26] inline-flex items-center gap-1 transition-colors disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer"
          >
            {copied ? (
              <>
                <Check className="w-3 h-3 text-emerald-400" />
                <span className="text-emerald-400">Copied</span>
              </>
            ) : (
              <>
                <Copy className="w-3 h-3" />
                Copy
              </>
            )}
          </button>
        </div>
      </div>

      {visible && (
        <div
          style={{ height: `${heightPx}px` }}
          className="bg-[#090B0E] overflow-y-auto px-5 py-2 font-mono text-[11px] leading-5 select-text"
        >
          {logs.length === 0 ? (
            <div className="text-[#525866]">Awaiting USB events &amp; hardware telemetry...</div>
          ) : (
            logs.map((l, i) => {
              const lvl = levelMeta(l.level);
              return (
                <div key={i} className="flex items-baseline gap-3">
                  <span className="text-[#525866] tabular-nums shrink-0">{l.timestamp}</span>
                  <span className={`w-10 shrink-0 font-semibold tracking-wide ${lvl.color}`}>
                    {lvl.label}
                  </span>
                  <span className="text-[#D1D5DB] break-words min-w-0">{l.message}</span>
                </div>
              );
            })
          )}
          <div ref={endRef} />
        </div>
      )}
    </div>
  );
}
