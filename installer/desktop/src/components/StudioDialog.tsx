import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { useEffect } from "react";

export type DialogKind = "info" | "warning" | "error" | "success";

export interface DialogRequest {
  title: string;
  body: string;
  kind: DialogKind;
  isConfirm: boolean;
  confirmLabel?: string;
  cancelLabel?: string;
}

interface Props {
  dialog: DialogRequest | null;
  onResolve: (accepted: boolean) => void;
}

export function StudioDialog({ dialog, onResolve }: Props) {
  useEffect(() => {
    if (!dialog) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onResolve(false);
      } else if (e.key === "Enter") {
        e.preventDefault();
        onResolve(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dialog, onResolve]);

  if (!dialog) return null;

  const iconMeta = (() => {
    switch (dialog.kind) {
      case "error":
        return {
          Icon: XCircle,
          ring: "bg-[#2A1215] border-[#5C2026] text-[#F87171]",
          btn: "bg-[#D9383E] hover:bg-[#E5484D] text-white",
        };
      case "warning":
        return {
          Icon: AlertTriangle,
          ring: "bg-[#241B0E] border-[#4E3817] text-amber-400",
          btn: "bg-[#2F81F7] hover:bg-[#3B8BF9] text-white",
        };
      case "success":
        return {
          Icon: CheckCircle2,
          ring: "bg-[#10261B] border-[#1F4A34] text-[#34D399]",
          btn: "bg-[#1D7A4C] hover:bg-[#228B57] text-white",
        };
      default:
        return {
          Icon: Info,
          ring: "bg-[#121F36] border-[#223B69] text-[#60A5FA]",
          btn: "bg-[#2F81F7] hover:bg-[#3B8BF9] text-white",
        };
    }
  })();

  const Icon = iconMeta.Icon;

  return (
    <div
      onClick={() => onResolve(false)}
      className="fixed inset-0 z-[100] bg-black/70 backdrop-blur-[2px] flex items-center justify-center p-4"
    >
      <div
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        className="w-full max-w-md rounded-xl bg-[#13161C] border border-[#262B36] shadow-[0_24px_64px_rgba(0,0,0,0.8)] overflow-hidden"
      >
        <div className="px-5 pt-5 pb-4 flex items-start gap-3.5">
          <div
            className={`w-9 h-9 rounded-lg border flex items-center justify-center shrink-0 ${iconMeta.ring}`}
          >
            <Icon className="w-4.5 h-4.5" />
          </div>

          <div className="flex-1 min-w-0">
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-[14px] font-semibold text-[#F3F4F6] leading-snug">
                {dialog.title}
              </h3>
              <button
                type="button"
                onClick={() => onResolve(false)}
                aria-label="Close dialog"
                className="p-1 -mr-1 -mt-1 rounded-md text-[#6B7280] hover:text-[#F3F4F6] hover:bg-[#1D212B] transition-colors cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
            <p className="text-[12.5px] text-[#9CA3AF] mt-1.5 leading-relaxed whitespace-pre-line break-words">
              {dialog.body}
            </p>
          </div>
        </div>

        <div className="px-5 py-3 bg-[#0E1014] border-t border-[#1F232C] flex items-center justify-end gap-2">
          {dialog.isConfirm && (
            <button
              type="button"
              onClick={() => onResolve(false)}
              className="px-3.5 py-1.5 rounded-lg bg-[#191D26] hover:bg-[#212632] border border-[#282E3B] text-xs font-medium text-[#E5E7EB] transition-colors cursor-pointer"
            >
              {dialog.cancelLabel || "Cancel"}
            </button>
          )}
          <button
            type="button"
            autoFocus
            onClick={() => onResolve(true)}
            className={`px-4 py-1.5 rounded-lg text-xs font-semibold transition-colors cursor-pointer ${iconMeta.btn}`}
          >
            {dialog.confirmLabel || (dialog.isConfirm ? "Confirm" : "OK")}
          </button>
        </div>
      </div>
    </div>
  );
}
