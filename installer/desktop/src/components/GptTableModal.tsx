import { HardDrive, X } from "lucide-react";
import { useEffect } from "react";
import { ProbeInfo, formatBytes } from "../types";

interface Props {
  open: boolean;
  probe: ProbeInfo | null;
  onClose: () => void;
}

export function GptTableModal({ open, probe, onClose }: Props) {
  useEffect(() => {
    if (!open || !probe) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, probe, onClose]);

  if (!open || !probe) return null;

  const getRowTone = (name: string) => {
    const key = name.trim().toLowerCase();
    if (key === "userdata") {
      return {
        row: "bg-[#1E6F4E]/12 hover:bg-[#1E6F4E]/18",
        dot: "bg-[#1E6F4E]",
        name: "text-[#D1FAE5] font-semibold",
      };
    }
    if (key === "esp") {
      return {
        row: "bg-[#C27803]/12 hover:bg-[#C27803]/18",
        dot: "bg-[#C27803]",
        name: "text-[#FDE68A] font-semibold",
      };
    }
    if (key === "linux") {
      return {
        row: "bg-[#2F81F7]/12 hover:bg-[#2F81F7]/18",
        dot: "bg-[#2F81F7]",
        name: "text-[#DBEAFE] font-semibold",
      };
    }
    return {
      row: "hover:bg-[#161A22]",
      dot: "",
      name: "text-[#E5E7EB]",
    };
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="UFS Partition Table"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-50 bg-black/70 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div className="w-full max-w-3xl max-h-[85vh] flex flex-col bg-[#13161C] border border-[#222630] rounded-xl shadow-[0_24px_48px_rgba(0,0,0,0.65)] overflow-hidden">
        {/* Header */}
        <div className="px-5 py-4 border-b border-[#1F232C] flex items-start justify-between gap-4 shrink-0">
          <div className="flex items-start gap-3 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-[#0D0F13] border border-[#1F232C] flex items-center justify-center shrink-0 mt-0.5">
              <HardDrive className="w-4 h-4 text-[#2F81F7]" />
            </div>
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-[#F3F4F6] truncate">
                UFS Partition Table ({probe.disk || "/dev/sda"})
              </h2>
              <p className="text-xs text-[#9CA3AF] font-mono tabular-nums mt-0.5">
                {probe.diskGib.toFixed(2)} GiB · {probe.sectorBytes} B logical · GPT {probe.sgdiskVerify}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Close GPT Inspector"
            className="p-1.5 rounded-lg text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#191D26] transition-colors cursor-pointer shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable Table */}
        <div className="flex-1 overflow-auto bg-[#0D0F13]">
          <table className="w-full text-left border-collapse font-mono text-xs tabular-nums">
            <thead className="sticky top-0 z-10 bg-[#13161C] border-b border-[#1F232C] text-[11px] font-sans font-medium text-[#6B7280]">
              <tr>
                <th className="py-2.5 px-4 w-12">#</th>
                <th className="py-2.5 px-4">Partition</th>
                <th className="py-2.5 px-4 text-right">Start Sector (512B)</th>
                <th className="py-2.5 px-4 text-right">Size</th>
                <th className="py-2.5 px-4">Block Device</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1F232C]">
              {probe.partitions.map((part) => {
                const tone = getRowTone(part.name);
                const sizeLabel =
                  part.sizeGib >= 1
                    ? `${part.sizeGib.toFixed(2)} GiB`
                    : formatBytes(part.size512 * 512);
                return (
                  <tr
                    key={`${part.number}-${part.name}`}
                    className={`transition-colors ${tone.row}`}
                  >
                    <td className="py-2 px-4 text-[#6B7280]">{part.number}</td>
                    <td className={`py-2 px-4 ${tone.name}`}>
                      <span className="inline-flex items-center gap-2">
                        {tone.dot && (
                          <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${tone.dot}`} />
                        )}
                        <span>{part.name}</span>
                      </span>
                    </td>
                    <td className="py-2 px-4 text-right text-[#9CA3AF]">
                      {part.start512.toLocaleString("en-US")}
                    </td>
                    <td className="py-2 px-4 text-right text-[#E5E7EB]">{sizeLabel}</td>
                    <td className="py-2 px-4 text-[#9CA3AF]">{part.dev}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Footer */}
        <div className="px-5 py-3 border-t border-[#1F232C] bg-[#13161C] flex flex-wrap items-center justify-between gap-3 shrink-0">
          <div className="flex flex-wrap items-center gap-4 text-[11px] text-[#9CA3AF] tabular-nums">
            <span>{probe.partitions.length} GPT entries</span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-[#1E6F4E]" />
              userdata
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-[#C27803]" />
              esp
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-[#2F81F7]" />
              linux
            </span>
          </div>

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
