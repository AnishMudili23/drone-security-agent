import { AlertOctagon, AlertTriangle, CheckCircle2, Info, ShieldAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export type Severity = "critical" | "high" | "medium" | "low" | "info";

const SEVERITY: Record<Severity, { icon: LucideIcon; cls: string }> = {
  critical: { icon: AlertOctagon, cls: "border-sev-critical text-sev-critical" },
  high: { icon: ShieldAlert, cls: "border-sev-high text-sev-high" },
  medium: { icon: AlertTriangle, cls: "border-sev-medium text-sev-medium" },
  low: { icon: Info, cls: "border-sev-low text-sev-low" },
  info: { icon: Info, cls: "border-sev-info text-sev-info" },
};

const BASE = "inline-flex items-center gap-1.5 whitespace-nowrap border px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider";

/** Severity is never colour alone: icon + uppercase label + colour. */
export function SeverityBadge({ severity, className }: { severity: string | null | undefined; className?: string }) {
  const key = (severity ?? "info").toLowerCase() as Severity;
  const s = SEVERITY[key] ?? SEVERITY.info;
  const Icon = s.icon;
  return (
    <span className={cn(BASE, s.cls, className)} aria-label={`severity ${key}`}>
      <Icon className="size-3" aria-hidden />
      {key}
    </span>
  );
}

const STATUS: Record<string, { label: string; cls: string }> = {
  awaiting_approval: { label: "Awaiting approval", cls: "border-brand-fill bg-brand-fill text-white" },
  executed: { label: "Executed", cls: "border-ink bg-ok text-ink" },
  ground_response: { label: "Ground response", cls: "border-sev-high bg-transparent text-sev-high" },
  partially_failed: { label: "Partially failed", cls: "border-ink bg-sev-high text-ink" },
  rejected_by_human: { label: "Rejected", cls: "border-fg bg-transparent text-fg" },
  logged_only: { label: "Logged only", cls: "border-line bg-transparent text-muted" },
};

export function StatusBadge({ status }: { status: string }) {
  const s = STATUS[status] ?? { label: status, cls: "border-line text-muted" };
  return (
    <span className={cn(BASE, s.cls)}>
      {status === "executed" && <CheckCircle2 className="size-3" aria-hidden />}
      {s.label}
    </span>
  );
}

export function Tag({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-flex items-center border border-line px-1.5 py-0.5 font-mono text-[10px] uppercase " +
      "tracking-wider text-muted", className)}>
      {children}
    </span>
  );
}
