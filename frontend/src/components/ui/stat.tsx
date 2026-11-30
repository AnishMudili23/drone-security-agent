import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/** KPI tile: big mono number, uppercase label, optional sub-line. */
export function Stat({ label, value, sub, accent, className }: {
  label: string; value: ReactNode; sub?: ReactNode; accent?: "gold" | "critical" | "ok"; className?: string;
}) {
  return (
    <div className={cn("border border-line bg-panel px-4 py-4",
      accent === "critical" && "border-sev-critical/70", accent === "gold" && "border-brand/50", className)}>
      <div className="font-mono text-[10px] font-medium uppercase tracking-[0.14em] text-muted">{label}</div>
      <div className={cn("mt-2 font-mono text-[28px] font-medium leading-none tabular-nums text-brand",
        accent === "critical" && "text-sev-critical", accent === "ok" && "text-ok")}>
        {value}
      </div>
      {sub && <div className="mt-2 text-[12px] text-fg-2">{sub}</div>}
    </div>
  );
}
