import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FastForward, Radio } from "lucide-react";
import { Link } from "react-router-dom";
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "@/api/client";
import { SiteMap } from "@/components/SiteMap";
import { SeverityBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition, Rise } from "@/components/ui/motion";
import { Stat } from "@/components/ui/stat";
import { Display, Eyebrow } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";
import { useConsole } from "@/lib/store";
import { cn } from "@/lib/cn";
import { NormalityPanel } from "@/components/NormalityPanel";

const STATUS = {
  idle: { label: "Standing by", cls: "border-line text-fg", text: "Replay the simulated day to start monitoring." },
  all_clear: { label: "All clear", cls: "border-ok text-ok", text: "No serious alerts." },
  attention: { label: "Serious alerts handled", cls: "border-sev-high text-sev-high", text: "No incident is waiting for a person." },
  action_needed: { label: "Action needed", cls: "border-sev-critical/70 bg-sev-critical/10 text-sev-critical", text: "waiting for human approval" },
} as const;

function StatusPanel() {
  const qc = useQueryClient();
  const ov = useQuery({ queryKey: ["overview"], queryFn: api.overview });
  const run = useMutation({ mutationFn: api.runAll, onSuccess: () => qc.invalidateQueries() });
  const o = ov.data;
  const key = (o?.status ?? "idle") as keyof typeof STATUS;
  const st = STATUS[key];
  return (
    <div className={cn("border bg-panel p-5", st.cls)}>
      <div className="font-mono text-xs font-bold uppercase tracking-[0.2em]">{st.label}</div>
      <p className="mt-1 text-sm text-fg-2">
        {key === "action_needed" ? `${o?.awaiting_approval} incident${o?.awaiting_approval === 1 ? "" : "s"} ${st.text}.` : st.text}
      </p>
      <div className="mt-4">
        {key === "idle" && <Button onClick={() => run.mutate()} disabled={run.isPending}><FastForward className="size-4" />Run the day</Button>}
        {key === "action_needed" && (
          <Link to="/approvals"><Button variant="secondary">
            Review approvals<ArrowRight className="size-4" /></Button></Link>
        )}
        {(key === "attention" || key === "all_clear") && (
          <Link to="/incidents" className="font-mono text-[11px] font-bold uppercase underline-offset-4 hover:underline">Incident log →</Link>
        )}
      </div>
    </div>
  );
}

export function Operations() {
  const ov = useQuery({ queryKey: ["overview"], queryFn: api.overview });
  const incidents = useQuery({ queryKey: ["incidents"], queryFn: api.incidents });
  const feed = useConsole((s) => s.feed);
  const o = ov.data;
  const sev = o?.alerts_by_severity ?? {};
  const tracked = o?.tracked_objects ?? {};
  const total = Object.values(tracked).reduce((a, b) => a + b, 0);
  const incidentFor = (alertId: string) => incidents.data?.find((i) => i.alert_id === alertId);
  return (
    <PageTransition>
      {/* hero: headline + status on the left, the live site on the right */}
      <section className="mb-8 grid gap-8 border-b border-line pb-8 xl:grid-cols-[1fr_minmax(420px,520px)] xl:items-center">
        <div>
          <Eyebrow>{o?.property_name ?? "Operations"}</Eyebrow>
          <Display className="mt-3">Security<br /><em>intelligence</em>.</Display>
          <p className="mt-5 max-w-xl text-[15px] leading-relaxed text-muted">
            One docked drone. Every frame perceived, tracked, indexed and checked by deterministic rules. Serious alerts go
            to a team of agents, and nothing flies without a person.
          </p>
          <div className="mt-6 max-w-md"><StatusPanel /></div>
        </div>
        <Card className="self-stretch">
          <CardHeader index="00" title="Site · live" right={<span className="font-mono text-[10px] uppercase text-brand">
            drone {o?.drone.status ?? "…"} · {zoneName(o?.drone.zone)}</span>} />
          <CardBody className="p-2"><SiteMap /></CardBody>
        </Card>
      </section>

      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Active drones" value={o?.drones ?? 1} sub={`${o?.drone.status ?? "-"} · ${zoneName(o?.drone.zone)}`} />
        <Stat label="Frames analysed" value={o?.frames ?? 0} sub={(o?.frames ?? 0) > (o?.total_frames ?? 0)
          ? `${o?.total_frames} in the day + ${(o?.frames ?? 0) - (o?.total_frames ?? 0)} from video` : `of ${o?.total_frames ?? 0} in the day`} />
        <Stat label="Objects tracked" value={total}
          sub={total ? `${tracked.person ?? 0} people · ${tracked.vehicle ?? 0} vehicles · ${total - (tracked.person ?? 0) - (tracked.vehicle ?? 0)} other` : "none yet"} />
        <Stat label="Critical alerts" value={sev.critical ?? 0} accent={sev.critical ? "critical" : undefined}
          sub={`${sev.high ?? 0} high · ${(sev.medium ?? 0) + (sev.low ?? 0)} other`} />
        <Stat label="Awaiting approval" value={o?.awaiting_approval ?? 0} accent={o?.awaiting_approval ? "gold" : undefined}
          sub={`${o?.safety_vetoes ?? 0} safety vetoes`} />
        <Stat label="Drone battery" value={`${Math.round(o?.drone.battery_pct ?? 0)}%`}
          accent={(o?.drone.battery_pct ?? 100) < 30 ? "critical" : "ok"} sub={o?.drone.link_ok ? "link ok" : "LINK DOWN"} />
      </div>

      {o?.summary && o.frames > 0 && (
        <Card tone="paper" className="mt-8">
          <CardBody className="font-display text-[19px] leading-relaxed text-paper-fg">
            <span className="mr-3 align-middle font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-brand-ink">■ Today</span>{o.summary}
          </CardBody>
        </Card>
      )}

      <div className="mt-8 grid gap-6 xl:grid-cols-[1.4fr_1fr]">
        <Card className="flex flex-col">
          <CardHeader index="01" title="Alerts per hour" right={<span className="font-mono text-[10px] text-muted">all severities</span>} />
          <CardBody className="min-h-64 flex-1">
            {o?.frames ? (
              <ResponsiveContainer width="100%" height="100%" minHeight={240}>
                <BarChart data={o.alerts_per_hour} margin={{ top: 8, right: 8, left: -24, bottom: 0 }}>
                  <XAxis dataKey="hour" stroke="var(--color-muted)" tick={{ fontSize: 10, fontFamily: "var(--font-mono)" }} tickLine={false} />
                  <YAxis allowDecimals={false} stroke="var(--color-muted)" tick={{ fontSize: 10, fontFamily: "var(--font-mono)" }} tickLine={false} axisLine={false} />
                  <Tooltip cursor={{ fill: "rgb(61 61 61 / .4)" }}
                    contentStyle={{ background: "var(--color-panel)", border: "2px solid var(--color-fg)", borderRadius: 0, fontFamily: "var(--font-mono)", fontSize: 12 }}
                    labelFormatter={(h) => `${h}:00`} />
                  <Bar dataKey="alerts" name="alerts" fill="var(--color-brand)" isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            ) : <p className="text-sm text-muted">No frames yet.</p>}
          </CardBody>
        </Card>

        <Card>
          <CardHeader index="02" title="Most recent serious alerts"
            right={<Link to="/incidents" className="font-mono text-[10px] uppercase text-brand hover:underline">Incidents →</Link>} />
          <CardBody className="space-y-1 p-2">
            {(o?.recent_serious ?? []).length === 0 && <p className="p-2 text-sm text-muted">None yet.</p>}
            {(o?.recent_serious ?? []).map((a, i) => {
              const inc = incidentFor(a.alert_id);
              const row = (
                <div className="grid grid-cols-[44px_1fr_auto] items-start gap-3 border border-transparent p-2 transition-colors hover:border-line hover:bg-raised">
                  <span className="pt-0.5 font-mono text-xs text-muted">{hhmm(a.ts)}</span>
                  <div>
                    <div className="flex flex-wrap gap-2"><SeverityBadge severity={a.severity} />{inc && <StatusBadge status={inc.status} />}</div>
                    <p className="mt-1.5 text-sm leading-snug">{a.message}</p>
                  </div>
                  {inc ? <ArrowRight className="mt-1 size-4 text-brand" /> : <span className="font-mono text-[10px] text-muted">{a.alert_id}</span>}
                </div>
              );
              return <Rise key={a.alert_id} i={i}>{inc ? <Link to={`/incidents/${inc.incident_id}`}>{row}</Link> : row}</Rise>;
            })}
          </CardBody>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader index="03" title="Live activity" right={<span className="flex items-center gap-1.5 font-mono text-[10px] text-muted"><Radio className="size-3" />backend event stream · {feed.length} events</span>} />
        <CardBody className="max-h-80 space-y-0 overflow-auto p-0 font-mono text-[12px]">
          {feed.length === 0 && <p className="p-4 font-sans text-sm text-muted">No events yet. Press <b>Step 20</b> or <b>Run day</b>.</p>}
          {feed.slice(0, 120).map((e) => (
            <div key={e.seq} className={cn("flex gap-3 border-b border-line/40 px-4 py-1.5", e.type === "alert" && "bg-sev-critical/10",
              e.type === "incident" && "bg-brand/10")}>
              <span className="w-12 shrink-0 text-muted">{e.type === "frame" ? hhmm(e.data.ts) : e.type === "alert" ? hhmm(e.data.timestamp) : ""}</span>
              <span className={cn("w-20 shrink-0 uppercase", e.type === "alert" ? "text-sev-high" : e.type === "incident" ? "text-brand" : "text-muted")}>{e.type}</span>
              <span className="min-w-0 flex-1 truncate">
                {e.type === "frame" && (e.data.logs.length ? e.data.logs.join(" · ") : e.data.description)}
                {e.type === "alert" && e.data.message}
                {e.type === "incident" && <Link className="hover:underline" to={`/incidents/${e.data.incident_id}`}>{e.data.incident_id} · {e.data.status.replace(/_/g, " ")} <ArrowRight className="inline size-3" /></Link>}
                {e.type === "drone" && "drone state changed"}
              </span>
            </div>
          ))}
        </CardBody>
      </Card>
      <div className="mt-6"><NormalityPanel index="04" /></div>
    </PageTransition>
  );
}
