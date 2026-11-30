import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, PlayCircle } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { api } from "@/api/client";
import { AgentGraph } from "@/components/AgentGraph";
import { AgentTimeline } from "@/components/AgentTimeline";
import { ApprovalPanel } from "@/components/ApprovalPanel";
import { SeverityBadge, StatusBadge, Tag } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { Eyebrow } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";
import { cn } from "@/lib/cn";

export function Investigation() {
  const { id = "" } = useParams();
  const inc = useQuery({ queryKey: ["incident", id], queryFn: () => api.incident(id) });
  const alertId = inc.data?.alert_id ?? "";
  const why = useQuery({ queryKey: ["explain", alertId], queryFn: () => api.explain(alertId), enabled: !!alertId });
  const entities = useQuery({ queryKey: ["entities"], queryFn: api.entities });
  // raised by a processed clip? then link to the moment in the footage (404 for simulated frames: no link)
  const moment = useQuery({ queryKey: ["video-moment", id], queryFn: () => api.videoLocate(id), retry: false });
  if (inc.isError) return <p className="text-sev-critical">Incident {id} not found.</p>;
  const r = inc.data;
  if (!r) return <p className="text-muted">Loading…</p>;
  const entity = entities.data?.find((e) => e.entity_id === r.entity_id);
  const ev = (why.data?.evidence ?? {}) as Record<string, unknown>;
  const det = (ev.detection ?? {}) as Record<string, unknown>;
  const analyst = r.messages.find((m) => m.from === "security_analyst");
  return (
    <PageTransition>
      <Link to="/incidents" className="mb-6 inline-flex items-center gap-2 font-mono text-[11px] uppercase text-muted hover:text-fg">
        <ArrowLeft className="size-3.5" />All incidents
      </Link>
      <header className="mb-8 border-b border-line pb-6">
        <Eyebrow>Investigation · {r.incident_id} · {hhmm(r.ts)} · {zoneName(r.zone)}</Eyebrow>
        <h1 className="mt-3 max-w-4xl font-display text-[24px] font-semibold leading-tight sm:text-[32px]">{r.alert}</h1>
        <div className="mt-4 flex flex-wrap gap-2"><SeverityBadge severity={r.threat} /><StatusBadge status={r.status} /><Tag>{r.rule_id}</Tag>{r.entity_id && <Tag>{r.entity_id}</Tag>}</div>
      </header>

      <div className="grid gap-6 xl:grid-cols-[1.25fr_1fr]">
        <div className="space-y-6">
          <Card>
            <CardHeader index="01" title="Agent execution" right={<span className="font-mono text-[10px] text-muted">LangGraph run · backend timestamps</span>} />
            <CardBody className="border-b border-line"><AgentGraph messages={r.messages} /></CardBody>
            <CardBody><AgentTimeline messages={r.messages} pending={r.status === "awaiting_approval"} /></CardBody>
          </Card>
        </div>

        <div className="space-y-6">
          <ApprovalPanel incident={r} index="02" />

          <Card>
            <CardHeader index="03" title="Video evidence" right={<Tag>{String(ev.frame_source ?? "")} frame {String(ev.frame_id ?? "")}</Tag>} />
            <CardBody className="space-y-3">
              {moment.data && (
                <Link to={`/live?video=${moment.data.job_id}&t=${moment.data.offset_s}`}
                  className="flex items-center gap-2 border border-brand px-3 py-2 font-mono text-[11px] uppercase tracking-wider text-brand hover:bg-brand/10">
                  <PlayCircle className="size-4" />Watch the footage · {moment.data.source} at {moment.data.offset_s.toFixed(1)} s
                </Link>
              )}
              <blockquote className="border-l-4 border-brand pl-3 text-sm italic leading-relaxed">“{String(ev.caption ?? "")}”</blockquote>
              {det.label != null && (
                <div className="font-mono text-[11px] text-muted">
                  DETECTION · {String(det.label)} · {String(det.action ?? "no action")} · confidence {String(det.confidence)} ·{" "}
                  <span className={cn(det.verified === true ? "text-ok" : det.verified === false ? "text-sev-high" : "")}>
                    {det.verified === undefined ? "simulated frame (no detector)" : det.verified ? "detector agreed" : "detector did not see it"}
                  </span>
                </div>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader index="04" title="Security reasoning" />
            <CardBody className="space-y-3 text-sm">
              {analyst && <p className="leading-relaxed">{analyst.content}</p>}
              <details className="group" open>
                <summary className="cursor-pointer font-mono text-[11px] font-bold uppercase tracking-wider text-brand">Why was this flagged?</summary>
                <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap border border-line bg-canvas p-3 font-mono text-[11.5px] leading-relaxed text-fg/90">
                  {why.data?.explanation ?? "…"}
                </pre>
              </details>
            </CardBody>
          </Card>

          {entity && (
            <Card>
              <CardHeader index="05" title={`Object history · ${entity.entity_id}`} right={<Tag>{entity.sightings} sightings</Tag>} />
              <CardBody>
                <div className="mb-3 text-sm">{entity.label}{entity.clothing ? ` in ${entity.clothing}` : ""}</div>
                {entity.possible_match && (
                  <div className="mb-3 border-l-4 border-brand bg-canvas px-3 py-2 text-sm">
                    <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-brand">Possible earlier sighting · </span>
                    {String(entity.possible_match.entity_id)}: {String(entity.possible_match.reason)}.
                    <span className="text-muted"> Soft link only: not merged, no effect on the alert.</span>
                  </div>
                )}
                <ol className="space-y-1 font-mono text-[12px]">
                  {entity.history.map((h, k) => (
                    <li key={k} className={cn("flex gap-3", String(h.ts) > String(r.ts) && "text-muted")}>
                      <span>{hhmm(String(h.ts))}</span><span className="capitalize">{zoneName(String(h.zone))}</span><span>{String(h.action ?? "")}</span>
                      {String(h.ts) > String(r.ts) && <span className="text-[10px] uppercase">after alert</span>}
                    </li>
                  ))}
                </ol>
              </CardBody>
            </Card>
          )}

          {(r.execution ?? []).length > 0 && (
            <Card>
              <CardHeader index="06" title="Executed actions" />
              <CardBody className="space-y-1 font-mono text-[12px]">
                {r.execution.map((x, k) => (
                  <div key={k} className="flex justify-between gap-3 border-b border-line/40 py-1">
                    <span>{String(x.command)}</span>
                    <span className={x.ok ? "text-ok" : "text-sev-critical"}>{x.ok ? "ok" : String(x.error ?? x.skipped ?? "failed")}{x.retried ? " (retried)" : ""}</span>
                  </div>
                ))}
              </CardBody>
            </Card>
          )}
        </div>
      </div>
    </PageTransition>
  );
}
