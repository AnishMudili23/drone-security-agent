import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { api, type Anomaly } from "@/api/client";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { cn } from "@/lib/cn";
import { hhmm, zoneName } from "@/lib/format";

const KINDS = [
  { key: "person", label: "People" },
  { key: "vehicle", label: "Vehicles" },
  { key: "", label: "All" },
] as const;

/** Learned normality: today's unusual visits next to the property's learned activity profile.
 * Context for people, never an alert: rules alone decide alerts. */
export function NormalityPanel({ index = "04" }: { index?: string }) {
  const [kind, setKind] = useState<string>("person");
  const anomalies = useQuery({ queryKey: ["anomalies"], queryFn: api.anomalies });
  const profile = useQuery({ queryKey: ["baseline", kind], queryFn: () => api.baseline(kind ? [kind] : undefined),
    retry: false });
  const rows = anomalies.data ?? [];
  const baselineOnly = rows.filter((a) => !a.caught_by_rules).length;
  const marks = new Set(rows.filter((a) => !kind || a.kind.split(":")[0] === kind)
    .map((a) => `${a.zone}|${Number(a.ts.slice(11, 13))}`));

  return (
    <Card>
      <CardHeader index={index} title="Unusual for this property"
        right={<span className="font-mono text-[10px] uppercase text-muted">
          learned from {profile.data?.days ?? "…"} past days · context, not alerts</span>} />
      <CardBody className="grid gap-6 xl:grid-cols-[1fr_1.15fr]">
        <div>
          <p className="text-sm text-fg-2">
            {rows.length === 0 ? "Nothing unusual yet. Replay the day to compare it with the property's history."
              : <>{rows.length} unusual visit{rows.length === 1 ? "" : "s"};{" "}
                <span className="text-brand">{baselineOnly} not caught by any rule</span>.</>}
          </p>
          <ul className="mt-3 space-y-2" aria-label="unusual activity">
            {rows.map((a) => <AnomalyRow key={a.anomaly_id} a={a} />)}
          </ul>
        </div>
        <div>
          <div className="flex items-center justify-between gap-3">
            <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-muted">
              Learned activity · share of days with activity, by zone and hour
            </div>
            <div className="flex gap-1" role="tablist" aria-label="activity kind">
              {KINDS.map((k) => (
                <button key={k.key} role="tab" aria-selected={kind === k.key} onClick={() => setKind(k.key)}
                  className={cn("border px-2 py-0.5 font-mono text-[10px] uppercase",
                    kind === k.key ? "border-brand-fill bg-brand-fill text-white" : "border-line text-muted hover:text-fg")}>
                  {k.label}
                </button>
              ))}
            </div>
          </div>
          {profile.isError ? <p className="mt-3 text-sm text-muted">Baseline disabled (USE_BASELINE=0).</p>
            : <Heatmap rows={profile.data?.rows ?? []} marks={marks} />}
          {!!profile.data?.regular_vehicles.length && (
            <p className="mt-3 text-[12px] text-muted">
              Regular vehicles: {profile.data.regular_vehicles.map(([l, n]) => `${l} (${n}/${profile.data!.days})`).join(" · ")}
            </p>
          )}
        </div>
      </CardBody>
    </Card>
  );
}

function AnomalyRow({ a }: { a: Anomaly }) {
  const span = a.last_seen && a.last_seen !== a.ts ? `${hhmm(a.ts)}–${hhmm(a.last_seen)}` : hhmm(a.ts);
  return (
    <li className="border border-line bg-canvas/40 px-3 py-2">
      <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] uppercase tracking-wider">
        <span className="text-brand">{span}</span>
        <span className="text-fg">{a.label}</span>
        <span className="text-muted">{a.zones.map(zoneName).join(" → ")}</span>
        <span className={cn("ml-auto border px-1.5 py-0.5 text-[10px]",
          a.caught_by_rules ? "border-line-strong text-muted" : "border-brand/60 text-brand")}>
          {a.caught_by_rules ? `also ${a.alert_ids.join(", ")}` : "baseline only"}
        </span>
      </div>
      <p className="mt-1 text-[13px] leading-snug text-fg-2">{a.summary.replace(/^Unusual: /, "")}</p>
    </li>
  );
}

function Heatmap({ rows, marks }: { rows: { zone: string; hours: number[] }[]; marks: Set<string> }) {
  if (!rows.length) return <p className="mt-3 text-sm text-muted">Loading profile…</p>;
  return (
    <div className="mt-3 overflow-x-auto">
      <div className="grid min-w-[560px] gap-px" style={{ gridTemplateColumns: "104px repeat(24, minmax(0, 1fr))" }}
        role="img" aria-label="activity heatmap: zones by hour; orange outline marks today's unusual activity">
        <div />
        {Array.from({ length: 24 }, (_, h) => (
          <div key={h} className="pb-1 text-center font-mono text-[9px] text-muted">{h % 3 === 0 ? String(h).padStart(2, "0") : ""}</div>
        ))}
        {rows.map((r) => (
          <Fragment key={r.zone}>
            <div className="truncate pr-2 font-mono text-[10px] uppercase leading-[18px] text-fg-2">{zoneName(r.zone)}</div>
            {r.hours.map((v, h) => {
              const marked = marks.has(`${r.zone}|${h}`);
              return (
                <div key={h} title={`${zoneName(r.zone)} ${String(h).padStart(2, "0")}:00 · ${Math.round(v * 100)}% of days`}
                  className={cn("h-[18px]", marked && "outline outline-2 -outline-offset-2 outline-brand")}
                  style={{ background: v > 0 ? `rgb(114 168 153 / ${0.15 + 0.85 * v})` : "var(--color-raised)" }} />
              );
            })}
          </Fragment>
        ))}
      </div>
      <div className="mt-2 flex items-center gap-3 font-mono text-[10px] text-muted">
        <span className="flex items-center gap-1.5"><span className="inline-block size-3 bg-raised" />never</span>
        <span className="flex items-center gap-1.5"><span className="inline-block size-3" style={{ background: "rgb(114 168 153 / .5)" }} />some days</span>
        <span className="flex items-center gap-1.5"><span className="inline-block size-3" style={{ background: "rgb(114 168 153 / 1)" }} />every day</span>
        <span className="flex items-center gap-1.5"><span className="inline-block size-3 outline outline-2 -outline-offset-2 outline-brand" />unusual today</span>
      </div>
    </div>
  );
}
