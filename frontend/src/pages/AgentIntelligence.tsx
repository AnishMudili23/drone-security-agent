import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { AgentGraph } from "@/components/AgentGraph";
import { SeverityBadge } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { SystemStack } from "@/components/SystemStack";
import { PageHeader } from "@/components/ui/typography";
import { AGENTS, clock, hhmm, isVeto, safetyStage } from "@/lib/format";
import { cn } from "@/lib/cn";

export function AgentIntelligence() {
  const q = useQuery({ queryKey: ["incidents"], queryFn: api.incidents });
  const incidents = q.data ?? [];
  const [sel, setSel] = useState<string | null>(null);
  const [onlyVeto, setOnlyVeto] = useState(false);
  const current = incidents.find((i) => i.incident_id === sel) ?? incidents[incidents.length - 1];
  const all = incidents.flatMap((i) => i.messages.filter((m) => m.from !== "supervisor").map((m) => ({ inc: i, m })));
  const counts: Record<string, { runs: number; vetoes: number }> = {};
  all.forEach(({ m }) => {
    counts[m.from] ??= { runs: 0, vetoes: 0 };
    counts[m.from].runs++;
    if (isVeto(m.content)) counts[m.from].vetoes++;
  });
  const log = all.filter(({ m }) => !onlyVeto || isVeto(m.content)).reverse();
  return (
    <PageTransition>
      <PageHeader eyebrow="Agent intelligence" title="How the team decided."
        lede="Every step below is a real LangGraph execution record from the backend: which agent ran, what it concluded, and where Safety or a human said no." />

      <section className="mb-8">
        <div className="mb-3 flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.14em] text-brand">
          <span className="size-1.5 bg-brand" aria-hidden />System architecture · live
        </div>
        <SystemStack />
      </section>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 xl:grid-cols-8">
        {Object.entries(AGENTS).filter(([k]) => k !== "supervisor").map(([k, a]) => (
          <div key={k} className={cn("border bg-panel p-3 shadow-hard-sm", counts[k]?.vetoes ? "border-sev-critical" : "border-line")}>
            <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-muted">{a.short}</div>
            <div className="mt-1 font-mono text-2xl font-bold">{counts[k]?.runs ?? 0}</div>
            <div className="font-mono text-[10px] text-muted">{counts[k]?.vetoes ? `${counts[k].vetoes} veto/reject` : a.role}</div>
          </div>
        ))}
      </div>

      <div className="mt-8 grid gap-6 xl:grid-cols-[1.3fr_1fr]">
        <Card>
          <CardHeader index="01" title="Execution graph"
            right={current && <Link to={`/incidents/${current.incident_id}`} className="font-mono text-[10px] uppercase text-brand hover:underline">open {current.incident_id} →</Link>} />
          <CardBody className="border-b border-line">
            {current ? <AgentGraph key={current.incident_id} messages={current.messages} />
              : <p className="text-sm text-muted">No incidents yet.</p>}
          </CardBody>
          <CardBody className="flex flex-wrap gap-2">
            {incidents.map((i) => (
              <button key={i.incident_id} onClick={() => setSel(i.incident_id)}
                className={cn("border px-2 py-1 text-left font-mono text-[11px]",
                  current?.incident_id === i.incident_id ? "border-brand-fill bg-brand-fill text-white" : "border-line text-muted hover:text-fg")}>
                {hhmm(i.ts)} · {i.rule_id}
              </button>
            ))}
          </CardBody>
        </Card>

        <Card>
          <CardHeader index="02" title="Execution log" right={
            <label className="flex items-center gap-2 font-mono text-[10px] uppercase text-muted">
              <input type="checkbox" checked={onlyVeto} onChange={(e) => setOnlyVeto(e.target.checked)} className="accent-[var(--color-brand)]" />
              vetoes only
            </label>} />
          <CardBody className="max-h-[540px] space-y-2 overflow-auto">
            {log.length === 0 && <p className="text-sm text-muted">Nothing to show.</p>}
            {log.map(({ inc, m }, k) => (
              <div key={k} className={cn("border-l pl-3 text-sm", isVeto(m.content) ? "border-sev-critical" : "border-line")}>
                <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] uppercase text-muted">
                  <span className="text-brand">{AGENTS[m.from]?.short ?? m.from}</span>
                  {m.from === "safety" && <span>{safetyStage(m.content)}</span>}
                  <span>{clock(m.ts)}</span>
                  <Link to={`/incidents/${inc.incident_id}`} className="hover:text-fg">{inc.incident_id}</Link>
                  <SeverityBadge severity={inc.threat} className="scale-90" />
                </div>
                <p className={cn("mt-0.5", isVeto(m.content) && "text-sev-critical")}>{m.content}</p>
              </div>
            ))}
          </CardBody>
        </Card>
      </div>
    </PageTransition>
  );
}
