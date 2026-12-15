import React from "react";
import { useMercStore } from "../store/useMercStore";
import type { ActivePhase } from "../types/merc";

export type MercLoaderPhase = ActivePhase | "NEUTRAL";

const SPINNER_SIZES = {
  xs: 14,
  sm: 20,
  md: 32,
  lg: 46,
} as const;

const PHASE_COLOR_CLASS: Record<MercLoaderPhase, string> = {
  RADAR: "text-sky-400",
  ESCUDO: "text-amber-400",
  BRUJULA: "text-indigo-400",
  DELTA: "text-emerald-400",
  NEUTRAL: "text-cyan-400",
};

const RADIAL_DOTS = Array.from({ length: 12 }, (_, i) => {
  const angleRad = ((i * 30 - 90) * Math.PI) / 180;
  const x = +(24 + 17 * Math.cos(angleRad)).toFixed(2);
  const y = +(24 + 17 * Math.sin(angleRad)).toFixed(2);
  const delay = `${(-(((12 - i) % 12) * 0.085)).toFixed(3)}s`;
  return { x, y, delay };
});

export interface MercSpinnerProps {
  size?: keyof typeof SPINNER_SIZES;
  phase?: MercLoaderPhase;
  className?: string;
}

/** Radial 12-dot progressive spinner matching MERC phase accent colors. */
export const MercSpinner: React.FC<MercSpinnerProps> = ({ size = "md", phase, className }) => {
  const storePhase = useMercStore((s) => s.activePhase);
  const effectivePhase = phase ?? storePhase;
  const px = SPINNER_SIZES[size];
  const colorCls = className ?? PHASE_COLOR_CLASS[effectivePhase];

  return (
    <svg
      viewBox="0 0 48 48"
      width={px}
      height={px}
      aria-hidden="true"
      className={`shrink-0 ${colorCls}`}
    >
      {RADIAL_DOTS.map((dot, i) => (
        <g key={i} transform={`translate(${dot.x}, ${dot.y})`}>
          <circle
            cx="0"
            cy="0"
            r="4.15"
            fill="currentColor"
            className="merc-spinner-dot"
            style={{ animationDelay: dot.delay }}
          />
        </g>
      ))}
    </svg>
  );
};

export interface MercLoaderProps {
  variant?: "panel" | "overlay";
  phase?: MercLoaderPhase;
  title?: string;
  label: string;
  className?: string;
}

/** Phase-aware loading panel or non-blocking overlay for MERC workspaces and maps. */
export const MercLoader: React.FC<MercLoaderProps> = ({
  variant = "panel",
  phase,
  title,
  label,
  className,
}) => {
  if (variant === "overlay") {
    return (
      <div
        role="status"
        aria-live="polite"
        className={`merc-loader-overlay absolute inset-0 z-20 flex items-center justify-center p-4 rounded-xl pointer-events-none transition-opacity ${className || ""}`}
      >
        <div className="merc-loader-card border rounded-2xl px-5 py-3.5 shadow-2xl flex items-center gap-3.5">
          <MercSpinner size="md" phase={phase} />
          <div className="text-left">
            {title && <div className="text-xs font-extrabold">{title}</div>}
            <div className="text-[11px] opacity-80 font-medium">{label}</div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className={`merc-panel p-8 flex flex-col items-center justify-center text-center gap-3 min-h-[200px] ${className || ""}`}
    >
      <MercSpinner size="lg" phase={phase} />
      {title && <div className="text-sm font-extrabold">{title}</div>}
      <div className="text-xs text-slate-400 max-w-md">{label}</div>
    </div>
  );
};
