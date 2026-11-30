import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, errorText } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { Stat } from "@/components/ui/stat";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { PageHeader } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";
import { useConsole } from "@/lib/store";

const tooltip = { background: "var(--color-panel)", border: "2px solid var(--color-fg)", borderRadius: 0,
  fontFamily: "var(--font-mono)", fontSize: 12 };
const tick = { fontSize: 10, fontFamily: "var(--font-mono)" };

function Series({ data, k, unit }: { data: { t: string; [k: string]: number | string }[]; k: string; unit: string }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
        <XAxis dataKey="t" stroke="var(--color-muted)" tick={tick} tickLine={false} minTickGap={40} />
        <YAxis stroke="var(--color-muted)" tick={tick} tickLine={false} axisLine={false} />
        <Tooltip contentStyle={tooltip} formatter={(v) => [`${v} ${unit}`, k]} />
        <Line type="stepAfter" dataKey={k} stroke="var(--color-brand)" strokeWidth={2} dot={false} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

/** Flight track: telemetry positions as a plotted path (no map tiles, so it works offline). */
function Track({ pts }: { pts: { lat: number; lon: number; zone: string }[] }) {
  if (!pts.length) return <p className="text-sm text-muted">No telemetry yet.</p>;
  const lats = pts.map((p) => p.lat), lons = pts.map((p) => p.lon);
  const [a, b, c, d] = [Math.min(...lats), Math.max(...lats), Math.min(...lons), Math.max(...lons)];
  const x = (lon: number) => 20 + ((lon - c) / (d - c || 1)) * 280;  // right margin for zone labels
  const y = (lat: number) => 220 - ((lat - a) / (b - a || 1)) * 200;
  const zones = new Map<string, { lat: number; lon: number }>();
  pts.forEach((p) => zones.set(p.zone, p));
  return (
    <svg viewBox="0 0 400 240" className="h-auto w-full" role="img" aria-label="flight track">
      <polyline fill="none" stroke="var(--color-line)" strokeWidth={1.5} points={pts.map((p) => `${x(p.lon)},${y(p.lat)}`).join(" ")} />
      {[...zones.entries()].map(([z, p]) => (
        <g key={z}>
          <rect x={x(p.lon) - 4} y={y(p.lat) - 4} width={8} height={8} fill="var(--color-brand)" />
          <text x={x(p.lon) + 8} y={y(p.lat) + 3} fontFamily="var(--font-mono)" fontSize={9} fill="var(--color-fg)">{zoneName(z)}</text>
        </g>
      ))}
      <rect x={x(pts[pts.length - 1].lon) - 6} y={y(pts[pts.length - 1].lat) - 6} width={12} height={12} fill="none" stroke="var(--color-sev-critical)" strokeWidth={2} />
    </svg>
  );
}

export function DroneIntelligence() {
  const qc = useQueryClient();
  const toast = useConsole((s) => s.toast);
  const drone = useQuery({ queryKey: ["drone"], queryFn: api.drone });
  const tel = useQuery({ queryKey: ["telemetry"], queryFn: api.telemetry });
  const [batt, setBatt] = useState(26);
  const inject = useMutation({
    mutationFn: api.inject,
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["drone"] }); toast({ tone: "info", title: "Drone state changed",
      body: "A pending incident's pre-flight check will see this." }); },
    onError: (e) => toast({ tone: "critical", title: "Injection failed", body: errorText(e) }),
  });
  const s = drone.data?.status;
  const series = (tel.data ?? []).map((p) => ({ t: hhmm(p.ts), battery: p.battery_pct, altitude: p.altitude_m }));
  return (
    <PageTransition>
      <PageHeader eyebrow="Drone intelligence" title={`dock-01, ${s?.status ?? "…"}.`}
        lede="Live state of the simulated drone behind the control API. Every command, who asked for it and the result is audited below." />
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Battery" value={`${Math.round(s?.battery_pct ?? 0)}%`} accent={(s?.battery_pct ?? 100) < 30 ? "critical" : "ok"} sub={`~${s?.est_flight_minutes ?? 0} min flight`} />
        <Stat label="Altitude" value={`${Math.round(s?.altitude_m ?? 0)} m`} sub="ceiling 120 m" />
        <Stat label="Status" value={<span className="text-base">{s?.status ?? "-"}</span>} sub={zoneName(s?.zone)} />
        <Stat label="Link" value={<span className="text-xl">{s?.link_ok ? "OK" : "DOWN"}</span>} accent={s?.link_ok ? "ok" : "critical"} />
        <Stat label="Payload" value={<span className="text-xl">{s?.spotlight ? "Spotlight" : s?.recording ? "Recording" : "Idle"}</span>} sub={s?.recording && s?.spotlight ? "+ recording" : undefined} />
        <Stat label="Flight ready" value={<span className="text-xl">{s?.flight_ready ? "Yes" : "No"}</span>} accent={s?.flight_ready ? "ok" : "critical"} />
      </div>

      <div className="mt-8 grid gap-6 lg:grid-cols-2">
        <Card><CardHeader index="01" title="Battery (%)" /><CardBody className="h-56"><Series data={series} k="battery" unit="%" /></CardBody></Card>
        <Card><CardHeader index="02" title="Altitude (m)" /><CardBody className="h-56"><Series data={series} k="altitude" unit="m" /></CardBody></Card>
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-[1fr_1fr]">
        <Card><CardHeader index="03" title="Flight track" /><CardBody><Track pts={tel.data ?? []} /></CardBody></Card>
        <Card tone="light">
          <CardHeader index="04" title="Failure injection (demo)" />
          <CardBody className="space-y-4">
            <p className="text-sm">Change the live drone, then approve a pending incident: Safety's pre-flight re-check vetoes the flight.</p>
            <div className="flex flex-wrap items-center gap-3">
              <label className="font-mono text-xs font-bold uppercase">Battery {batt}%
                <input type="range" min={5} max={100} value={batt} onChange={(e) => setBatt(+e.target.value)} className="ml-3 align-middle accent-[var(--color-ink)]" />
              </label>
              <Button size="sm" variant="secondary" onClick={() => inject.mutate({ battery_pct: batt })}>Apply battery</Button>
            </div>
            <div className="flex flex-wrap gap-3">
              <Button size="sm" variant="danger" onClick={() => inject.mutate({ link_ok: false })}>Drop link</Button>
              <Button size="sm" variant="approve" onClick={() => inject.mutate({ link_ok: true })}>Restore link</Button>
              <Button size="sm" variant="secondary" onClick={() => inject.mutate({ fail_next: 2 })}>Next 2 commands time out</Button>
            </div>
          </CardBody>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader index="05" title="Command history (drone API audit log)" />
        <Table>
          <thead><tr><Th>Time</Th><Th>Command</Th><Th>Params</Th><Th>Requested by</Th><Th>Result</Th></tr></thead>
          <tbody>
            {[...(drone.data?.audit ?? [])].reverse().map((e, k) => (
              <Tr key={k}>
                <Td className="font-mono text-xs">{String(e.ts).slice(11)}</Td>
                <Td className="font-mono text-xs font-bold">{String(e.command)}</Td>
                <Td className="font-mono text-[11px] text-muted">{JSON.stringify(e.params)}</Td>
                <Td className="font-mono text-[11px]">{String(e.requested_by)}</Td>
                <Td className={e.ok ? "text-ok" : "text-sev-critical"}>{e.ok ? "ok" : String(e.error)}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
        {!drone.data?.audit.length && <p className="p-4 text-sm text-muted">No commands yet. Approve an incident to dispatch the drone.</p>}
      </Card>
    </PageTransition>
  );
}
