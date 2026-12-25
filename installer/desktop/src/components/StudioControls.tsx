import { Check, ChevronDown, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

interface CheckboxProps {
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  accent?: "sky" | "emerald";
}

export function StudioCheckbox({
  checked,
  disabled = false,
  onChange,
  label,
  accent = "sky",
}: CheckboxProps) {
  const checkedCls =
    accent === "emerald"
      ? "bg-[#2EA043] border-[#2EA043] text-white"
      : "bg-[#2F81F7] border-[#2F81F7] text-white";

  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={checked}
      disabled={disabled}
      onClick={() => !disabled && onChange(!checked)}
      className={`group inline-flex items-center gap-2.5 text-left text-xs transition-colors ${
        disabled ? "opacity-45 cursor-not-allowed text-[#6B7280]" : "cursor-pointer text-[#E5E7EB] hover:text-[#F3F4F6]"
      }`}
    >
      <span
        className={`w-4 h-4 rounded-[4px] border flex items-center justify-center shrink-0 transition-colors duration-150 ${
          checked
            ? checkedCls
            : "bg-[#0D0F13] border-[#2F3542] group-hover:border-[#4B5563]"
        }`}
      >
        <Check
          className={`w-3 h-3 text-white transition-transform duration-150 ${checked ? "scale-100" : "scale-0"}`}
          strokeWidth={2.75}
        />
      </span>
      <span className="leading-snug">{label}</span>
    </button>
  );
}

interface SelectOption {
  value: string;
  label: string;
  badge?: string;
}

interface SelectProps {
  value: string;
  options: SelectOption[];
  onChange: (val: string) => void;
  placeholder?: string;
}

export function StudioSelect({ value, options, onChange, placeholder = "Select..." }: SelectProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [coords, setCoords] = useState<{ top: number; left: number; width: number; openUp: boolean }>({
    top: 0,
    left: 0,
    width: 240,
    openUp: false,
  });
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const updateCoords = () => {
    if (!triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom;
    const openUp = spaceBelow < 245 && rect.top > spaceBelow;
    setCoords({
      top: openUp ? rect.top - 6 : rect.bottom + 6,
      left: rect.left,
      width: rect.width,
      openUp,
    });
  };

  useEffect(() => {
    if (!open) return;
    updateCoords();
    const onDocClick = (e: MouseEvent) => {
      const target = e.target as Node;
      if (
        triggerRef.current &&
        !triggerRef.current.contains(target) &&
        menuRef.current &&
        !menuRef.current.contains(target)
      ) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onRelayout = () => updateCoords();
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onRelayout);
    window.addEventListener("scroll", onRelayout, true);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onRelayout);
      window.removeEventListener("scroll", onRelayout, true);
    };
  }, [open]);

  const selected = options.find((o) => o.value === value);
  const filtered = options.filter((o) =>
    `${o.label} ${o.value}`.toLowerCase().includes(query.trim().toLowerCase())
  );

  return (
    <div className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => {
          setQuery("");
          setOpen((v) => !v);
        }}
        className={`w-full rounded-lg bg-[#0D0F13] border px-3 py-2 text-xs font-mono flex items-center justify-between gap-2 transition-colors cursor-pointer focus:outline-none focus:border-[#2F81F7] ${
          open ? "border-[#2F81F7] text-[#F3F4F6]" : "border-[#222630] text-[#F3F4F6] hover:border-[#2F3542]"
        }`}
      >
        <span className="truncate flex items-center gap-2">
          <span>{selected?.label || placeholder}</span>
          {selected?.badge && (
            <span className="text-[10px] font-sans font-medium px-1.5 py-0.5 rounded bg-[#162B22] text-emerald-400">
              {selected.badge}
            </span>
          )}
        </span>
        <ChevronDown
          className={`w-3.5 h-3.5 text-[#6B7280] shrink-0 transition-transform duration-150 ${
            open ? "rotate-180 text-[#9CA3AF]" : ""
          }`}
        />
      </button>

      {open &&
        createPortal(
          <div
            ref={menuRef}
            style={{
              position: "fixed",
              left: coords.left,
              width: coords.width,
              ...(coords.openUp
                ? { bottom: window.innerHeight - coords.top }
                : { top: coords.top }),
            }}
            className="z-[9999] rounded-lg bg-[#161922] border border-[#282E3B] shadow-[0_12px_32px_rgba(0,0,0,0.65)] overflow-hidden"
          >
            <div className="p-2 border-b border-[#1F232C] flex items-center gap-2 bg-[#13161C]">
              <Search className="w-3.5 h-3.5 text-[#6B7280] shrink-0" />
              <input
                type="text"
                autoFocus
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search timezone..."
                className="w-full bg-transparent text-xs font-mono text-[#F3F4F6] placeholder:text-[#6B7280] focus:outline-none"
              />
            </div>

            <div className="max-h-52 overflow-y-auto p-1 space-y-0.5">
              {filtered.length === 0 ? (
                <div className="px-3 py-2 text-xs text-[#6B7280] font-mono">No matches</div>
              ) : (
                filtered.map((opt) => {
                  const active = opt.value === value;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => {
                        onChange(opt.value);
                        setOpen(false);
                      }}
                      className={`w-full px-2.5 py-1.5 rounded-md text-left text-xs font-mono flex items-center justify-between gap-2 transition-colors cursor-pointer ${
                        active
                          ? "bg-[#1F2532] text-[#F3F4F6]"
                          : "text-[#9CA3AF] hover:bg-[#191D26] hover:text-[#F3F4F6]"
                      }`}
                    >
                      <span className="truncate flex items-center gap-2">
                        <span>{opt.label}</span>
                        {opt.badge && (
                          <span className="text-[10px] font-sans font-medium px-1.5 py-0.5 rounded bg-[#162B22] text-emerald-400">
                            {opt.badge}
                          </span>
                        )}
                      </span>
                      {active && <Check className="w-3.5 h-3.5 text-[#2F81F7] shrink-0" strokeWidth={2.25} />}
                    </button>
                  );
                })
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
