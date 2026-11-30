import { motion } from "framer-motion";
import { Check, Hourglass, OctagonX } from "lucide-react";
import type { AgentMessage } from "@/api/client";
import { AGENTS, clock, isVeto, safetyStage } from "@/lib/format";
import { cn } from "@/lib/cn";

/** The incident as numbered steps, straight from the backend's agent message log (IncidentState.messages).
 * Safety's three checkpoints are named; vetoes and rejections are marked; a pending human step is shown last. */
export function AgentTimeline({ messages, pending }: { messages: AgentMessage[]; pending: boolean }) {
  const steps = messages.filter((m) => m.from !== "supervisor");
  const parallel = messages.find((m) => m.from === "supervisor" && m.content.includes("in parallel"));
  return (
    <ol className="space-y-0" aria-label="agent execution">
      {parallel && (
        <li className="mb-3 border-l border-dashed border-brand pl-4 font-mono text-[11px] uppercase tracking-wider text-brand">
          Supervisor · perception, tracking and telemetry run in parallel
        </li>
      )}
      {steps.map((m, i) => {
        const agent = AGENTS[m.from] ?? { label: m.from, short: m.from.slice(0, 3).toUpperCase(), role: "" };
        const veto = isVeto(m.content);
        const name = m.from === "safety" ? `${agent.label} · ${safetyStage(m.content)}` : agent.label;
        return (
          <motion.li key={`${m.from}-${i}`} initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }}
            transition={{ delay: Math.min(i, 12) * 0.04 }}
            className={cn("relative grid grid-cols-[44px_1fr] gap-3 border-l py-3 pl-4",
              veto ? "border-sev-critical" : "border-line")}>
            <span className={cn("flex size-9 items-center justify-center border font-mono text-[10px] font-bold",
              veto ? "border-sev-critical text-sev-critical" : "border-brand text-brand")}>
              {String(i + 1).padStart(2, "0")}
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                {veto ? <OctagonX className="size-4 text-sev-critical" aria-label="veto" />
                  : <Check className="size-4 text-ok" aria-label="done" />}
                <span className="font-mono text-xs font-bold uppercase tracking-wider">{name}</span>
                {m.ts && <span className="font-mono text-[10px] text-muted">{clock(m.ts)}</span>}
              </div>
              <p className={cn("mt-1 text-sm leading-relaxed", veto ? "text-sev-critical" : "text-fg/90")}>{m.content}</p>
            </div>
          </motion.li>
        );
      })}
      {pending && (
        <li className="grid grid-cols-[44px_1fr] gap-3 border-l border-brand py-3 pl-4">
          <span className="flex size-9 animate-pulse items-center justify-center border border-brand-fill bg-brand-fill text-white">
            <Hourglass className="size-4" />
          </span>
          <div className="font-mono text-xs font-bold uppercase tracking-wider text-brand">
            Human approval required
            <p className="mt-1 font-sans text-sm normal-case tracking-normal text-fg/90">
              No drone action until a person decides. Safety re-checks the drone right before flying.
            </p>
          </div>
        </li>
      )}
    </ol>
  );
}
