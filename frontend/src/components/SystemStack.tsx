import { useQuery } from "@tanstack/react-query";
import { ArrowDown } from "lucide-react";
import { api } from "@/api/client";
import { cn } from "@/lib/cn";

/** This system's architecture as stacked layers (the layered-diagram pattern from the design reference, with our
 * own content), each layer annotated with a live count from the backend so the diagram shows the running system,
 * not a picture of it. Layers and tags mirror docs/ARCHITECTURE.md. */
type Layer = { n: string; name: string; tags: string[]; metric?: (o: Counts) => string; accent?: boolean };
type Counts = { frames: number; detections: number; tracked: number; alerts: number; serious: number;
  incidents: number; awaiting: number; vetoes: number };

const LAYERS: (Layer & { link?: string })[] = [
  { n: "01", name: "Inputs", tags: ["Docked drone camera", "Telemetry: GPS · altitude · battery", "Simulated 24 h patrol", "Real video clips"],
    metric: (o) => `${o.frames} frames` },
  { n: "02", name: "Perception", tags: ["Qwen2.5-VL 3B captions", "YOLOv8n second opinion", "Caption parser", "VLM × YOLO fusion"],
    metric: (o) => `${o.detections} detections`, link: "frames + telemetry" },
  { n: "03", name: "Memory", tags: ["Entity tracker", "Soft re-ID links", "SQLite + FTS5", "Chroma · MiniLM", "Hierarchical context"],
    metric: (o) => `${o.tracked} objects tracked` },
  { n: "04", name: "Decisions", tags: ["10 deterministic rules", "Evidence per alert", "Supersede + cooldown", "LLM never decides"],
    metric: (o) => `${o.alerts} alerts · ${o.serious} serious` },
  { n: "05", name: "Agent team · LangGraph", accent: true,
    tags: ["Supervisor", "Perception", "Tracking / memory", "Telemetry", "Security analyst", "Safety × 3", "Response"],
    metric: (o) => `${o.incidents} incidents · ${o.vetoes} vetoes`, link: "HIGH / CRITICAL alert" },
  { n: "06", name: "Human + action", tags: ["Durable approval interrupt", "Pre-flight re-check", "Executor", "Drone control API", "Incident memory"],
    metric: (o) => `${o.awaiting} awaiting a human` },
];

const INTERFACES = ["FastAPI REST", "WebSocket events", "React console", "Q&A agent · 10 tools", "explain.py", "LangSmith traces"];

export function SystemStack() {
  const ov = useQuery({ queryKey: ["overview"], queryFn: api.overview });
  const o = ov.data;
  const sev = o?.alerts_by_severity ?? {};
  const counts: Counts = {
    frames: o?.frames ?? 0, detections: o?.detections ?? 0,
    tracked: Object.values(o?.tracked_objects ?? {}).reduce((a, b) => a + b, 0),
    alerts: Object.values(sev).reduce((a, b) => a + b, 0), serious: (sev.critical ?? 0) + (sev.high ?? 0),
    incidents: Object.values(o?.incidents_by_status ?? {}).reduce((a, b) => a + b, 0),
    awaiting: o?.awaiting_approval ?? 0, vetoes: o?.safety_vetoes ?? 0,
  };
  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_220px]" aria-label="system architecture">
      <ol className="space-y-0">
        {LAYERS.map((l) => (
          <li key={l.n}>
            {l.link && (
              <div className="flex items-center gap-2 py-1.5 pl-4 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">
                <ArrowDown className="size-3 text-brand" aria-hidden />{l.link}
              </div>
            )}
            <div className={cn("grid gap-3 border px-4 py-3 md:grid-cols-[190px_1fr_auto] md:items-center",
              l.accent ? "border-brand/60 bg-brand/[0.06]" : "border-line bg-panel")}>
              <div className="flex items-baseline gap-3">
                <span className="font-mono text-[11px] font-semibold text-brand">{l.n}</span>
                <span className="font-display text-[17px] text-fg">{l.name}</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {l.tags.map((t) => (
                  <span key={t} className="border border-line-strong px-2 py-0.5 font-mono text-[10.5px] text-fg-2">{t}</span>
                ))}
              </div>
              {l.metric && (
                <span className="whitespace-nowrap font-mono text-[11px] tabular-nums text-brand">{l.metric(counts)}</span>
              )}
            </div>
          </li>
        ))}
      </ol>
      <div className="border border-line bg-panel p-4">
        <div className="mb-3 flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.14em] text-muted">
          <span className="size-1.5 bg-brand" aria-hidden />Interfaces
        </div>
        <ul className="space-y-1.5">
          {INTERFACES.map((t) => <li key={t} className="border border-line-strong px-2 py-1 font-mono text-[10.5px] text-fg-2">{t}</li>)}
        </ul>
        <p className="mt-4 text-[12px] leading-relaxed text-muted">Rules decide every alert. Every flight passes three safety checks and a person.</p>
      </div>
    </div>
  );
}
