export function BrandLogo({ className = "w-7 h-7" }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 512 512"
      className={className}
      fill="none"
      aria-label="Pipa Dual-Boot Studio Logo"
    >
      <defs>
        <linearGradient id="pipaBezel" x1="24" y1="24" x2="488" y2="488" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#E2E8F0" />
          <stop offset="50%" stopColor="#94A3B8" />
          <stop offset="100%" stopColor="#475569" />
        </linearGradient>
        <linearGradient id="pipaSlotA" x1="28" y1="28" x2="290" y2="484" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#34D399" />
          <stop offset="55%" stopColor="#059669" />
          <stop offset="100%" stopColor="#047857" />
        </linearGradient>
        <linearGradient id="pipaSlotB" x1="220" y1="28" x2="484" y2="484" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#38BDF8" />
          <stop offset="50%" stopColor="#2563EB" />
          <stop offset="100%" stopColor="#1E40AF" />
        </linearGradient>
        <clipPath id="pipaFullClip">
          <rect x="34" y="54" width="444" height="404" rx="82" />
        </clipPath>
      </defs>

      <rect x="12" y="32" width="488" height="448" rx="102" fill="url(#pipaBezel)" />
      <rect x="22" y="42" width="468" height="428" rx="92" fill="#0B0E14" />

      <g clipPath="url(#pipaFullClip)">
        <rect x="34" y="54" width="444" height="404" fill="url(#pipaSlotB)" />
        <path d="M34 54 H304 L208 458 H34 Z" fill="url(#pipaSlotA)" />
        <line x1="304" y1="48" x2="208" y2="464" stroke="#F8FAFC" strokeWidth="18" strokeLinecap="round" />

        <g transform="translate(76, 178)" fill="#FFFFFF">
          <line x1="34" y1="14" x2="16" y2="-18" stroke="#FFFFFF" strokeWidth="16" strokeLinecap="round" />
          <line x1="106" y1="14" x2="124" y2="-18" stroke="#FFFFFF" strokeWidth="16" strokeLinecap="round" />
          <path d="M8 78 C8 32, 36 4, 70 4 C104 4, 132 32, 132 78 Z" />
          <circle cx="46" cy="48" r="11" fill="#047857" />
          <circle cx="94" cy="48" r="11" fill="#047857" />
          <rect x="8" y="92" width="124" height="46" rx="16" />
        </g>

        <g transform="translate(278, 152)">
          <path
            d="M78 8 C46 8 30 30 30 62 C30 88 14 122 6 148 C0 166 14 184 36 184 L120 184 C142 184 156 166 150 148 C142 122 126 88 126 62 C126 30 110 8 78 8 Z"
            fill="#0F172A"
            stroke="#FFFFFF"
            strokeWidth="12"
            strokeLinejoin="round"
          />
          <ellipse cx="78" cy="128" rx="38" ry="44" fill="#FFFFFF" />
          <circle cx="60" cy="52" r="11" fill="#FFFFFF" />
          <circle cx="96" cy="52" r="11" fill="#FFFFFF" />
          <circle cx="62" cy="52" r="5" fill="#0F172A" />
          <circle cx="94" cy="52" r="5" fill="#0F172A" />
          <path d="M56 72 Q78 96 100 72 Q78 62 56 72 Z" fill="#FBBF24" />
          <ellipse cx="46" cy="184" rx="24" ry="12" fill="#FBBF24" />
          <ellipse cx="110" cy="184" rx="24" ry="12" fill="#FBBF24" />
        </g>
      </g>
    </svg>
  );
}
