import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { api, type Incident } from "@/api/client";
import { ApprovalPanel } from "@/components/ApprovalPanel";
import { SeverityBadge, StatusBadge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { PageHeader } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";

export function IncidentTable({ rows, empty }: { rows: Incident[]; empty: string }) {
  const nav = useNavigate();
  if (!rows.length) return <p className="p-6 text-sm text-muted">{empty}</p>;
  return (
    <Table>
      <thead><tr><Th>Time</Th><Th>Incident</Th><Th>Zone</Th><Th>Threat</Th><Th>Status</Th><Th>Actions</Th><Th /></tr></thead>
      <tbody>
        {rows.map((r) => (
          <Tr key={r.incident_id} className="cursor-pointer" onClick={() => nav(`/incidents/${r.incident_id}`)}>
            <Td className="font-mono">{hhmm(r.ts)}</Td>
            <Td><div className="font-medium">{r.alert}</div><div className="font-mono text-[10px] text-muted">{r.incident_id} · {r.rule_id}</div></Td>
            <Td className="capitalize">{zoneName(r.zone)}</Td>
            <Td><SeverityBadge severity={r.threat} /></Td>
            <Td><StatusBadge status={r.status} /></Td>
            <Td className="font-mono text-[11px] text-muted">{(r.proposed_actions ?? []).join(", ")}</Td>
            <Td><ChevronRight className="size-4 text-brand" /></Td>
          </Tr>
        ))}
      </tbody>
    </Table>
  );
}

export function Incidents() {
  const q = useQuery({ queryKey: ["incidents"], queryFn: api.incidents });
  const rows = [...(q.data ?? [])].reverse();
  return (
    <PageTransition>
      <PageHeader eyebrow="Incident management" title="Every serious alert, worked."
        lede="Each HIGH or CRITICAL alert opens an incident that the multi-agent team investigates. Open one to see what every agent concluded and why." />
      <Card><IncidentTable rows={rows} empty="No incidents yet. Replay the patrol from the top bar." /></Card>
    </PageTransition>
  );
}

function DecisionCard({ incident }: { incident: Incident }) {
  const analyst = incident.messages.find((m) => m.from === "security_analyst");
  const telemetry = incident.messages.find((m) => m.from === "telemetry");
  const perception = incident.messages.find((m) => m.from === "perception");
  return (
    <div className="grid gap-4 xl:grid-cols-[1fr_minmax(360px,440px)]">
      <Card tone="dark">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
          <span className="font-mono text-xs font-bold text-brand">{hhmm(incident.ts)}</span>
          <SeverityBadge severity={incident.threat} />
          <span className="font-mono text-[10px] uppercase text-muted">{incident.incident_id} · {zoneName(incident.zone)}</span>
        </div>
        <div className="space-y-4 p-4">
          <h3 className="text-lg font-semibold leading-snug">{incident.alert}</h3>
          {[["Seen", perception], ["Drone", telemetry], ["Assessment", analyst]].map(([k, m]) => m && typeof m !== "string" && (
            <div key={k as string} className="grid grid-cols-[100px_1fr] gap-3 text-sm">
              <span className="font-mono text-[10px] font-bold uppercase tracking-wider text-muted">{k as string}</span>
              <span className="leading-relaxed">{m.content}</span>
            </div>
          ))}
          <Link to={`/incidents/${incident.incident_id}`} className="inline-flex items-center gap-1 font-mono text-[11px] font-bold uppercase text-brand hover:underline">
            Full investigation<ChevronRight className="size-3.5" />
          </Link>
        </div>
      </Card>
      <ApprovalPanel incident={incident} />
    </div>
  );
}

export function Approvals() {
  const q = useQuery({ queryKey: ["incidents"], queryFn: api.incidents });
  const pending = (q.data ?? []).filter((i) => i.status === "awaiting_approval");
  const decided = (q.data ?? []).filter((i) => i.approval).reverse();
  return (
    <PageTransition>
      <PageHeader eyebrow="Human approval" title="Nothing flies without a person."
        lede="These plans passed Safety's capability and plan checks. Approving runs a final pre-flight check before any command reaches the drone." />
      <div className="mb-3 font-mono text-[11px] font-bold uppercase tracking-[0.18em] text-brand">Waiting for a decision · {pending.length}</div>
      {pending.length === 0 && <Card tone="flat"><p className="p-6 text-sm text-muted">Queue is empty. New HIGH/CRITICAL incidents with a flight plan appear here.</p></Card>}
      <div className="space-y-6">
        {pending.map((i) => <DecisionCard key={i.incident_id} incident={i} />)}
      </div>
      <Card className="mt-10">
        <div className="border-b border-line px-4 py-2.5 font-mono text-[11px] font-bold uppercase tracking-[0.18em]">Decided · {decided.length}</div>
        <IncidentTable rows={decided} empty="No decisions yet." />
      </Card>
    </PageTransition>
  );
}
