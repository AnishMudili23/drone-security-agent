import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import { Tag } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { Table, Td, Th, Tr } from "@/components/ui/table";
import { PageHeader } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";
import { cn } from "@/lib/cn";

const input = "h-10 border border-line bg-canvas px-3 font-mono text-sm text-fg placeholder:text-muted focus:border-brand focus:outline-none";
const ZONES = ["", "main_gate", "driveway", "garage", "front_door", "backyard", "perimeter_fence", "parking_lot", "warehouse"];

export function History() {
  const [f, setF] = useState({ term: "truck", object_type: "", zone: "", start: "", end: "" });
  const [sem, setSem] = useState("someone trying to break in over the boundary wall");
  const [kind, setKind] = useState("all");
  const rows = useQuery({ queryKey: ["query", f], queryFn: () => api.query(Object.fromEntries(Object.entries(f).filter(([, v]) => v))) });
  const hits = useQuery({ queryKey: ["search", sem], queryFn: () => api.search(sem), enabled: sem.length > 2 });
  const ents = useQuery({ queryKey: ["entities"], queryFn: api.entities });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <PageTransition>
      <PageHeader eyebrow="Historical intelligence" title="Search the day."
        lede="Exact queries over the SQLite index, meaning-based search over MiniLM embeddings, and the entity memory: one row per real-world object." />

      <Card>
        <CardHeader index="01" title="Structured query" right={<Tag>{rows.data?.length ?? 0} rows</Tag>} />
        <CardBody className="grid gap-3 md:grid-cols-5">
          <input aria-label="term" className={input} placeholder="term: truck, f150, person" value={f.term} onChange={set("term")} />
          <select aria-label="object type" className={input} value={f.object_type} onChange={set("object_type")}>
            {["", "person", "vehicle", "animal", "package"].map((o) => <option key={o} value={o}>{o || "any type"}</option>)}
          </select>
          <select aria-label="zone" className={input} value={f.zone} onChange={set("zone")}>
            {ZONES.map((z) => <option key={z} value={z}>{z ? zoneName(z) : "any zone"}</option>)}
          </select>
          <input aria-label="from" className={input} placeholder="from HH:MM" value={f.start} onChange={set("start")} />
          <input aria-label="to" className={input} placeholder="to HH:MM" value={f.end} onChange={set("end")} />
        </CardBody>
        <Table>
          <thead><tr><Th>Time</Th><Th>Entity</Th><Th>Type</Th><Th>Log</Th></tr></thead>
          <tbody>{(rows.data ?? []).slice(0, 100).map((r, k) => (
            <Tr key={k}><Td className="font-mono">{hhmm(r.ts)}</Td><Td className="font-mono text-brand">{r.entity_id}</Td><Td>{r.object_type}</Td><Td>{r.log_line}</Td></Tr>
          ))}</tbody>
        </Table>
      </Card>

      <Card className="mt-6">
        <CardHeader index="02" title="Semantic search" right={<Tag>{hits.data?.length && hits.data[0].text === undefined
          ? "keyword fallback · bm25 (vector index off)" : "top 5 · MiniLM cosine"}</Tag>} />
        <CardBody><input aria-label="semantic query" className={cn(input, "w-full")} value={sem} onChange={(e) => setSem(e.target.value)} /></CardBody>
        <Table>
          <thead><tr><Th>Time</Th><Th>Zone</Th><Th>Frame</Th><Th>Score</Th></tr></thead>
          <tbody>{(hits.data ?? []).map((h, k) => (
            <Tr key={k}><Td className="font-mono">{hhmm(h.ts)}</Td><Td className="capitalize">{zoneName(h.zone)}</Td><Td>{h.text ?? h.description}</Td>
              <Td className="font-mono">{typeof h.score === "number" ? h.score.toFixed(2) : "-"}</Td></Tr>
          ))}</tbody>
        </Table>
      </Card>

      <Card className="mt-6">
        <CardHeader index="03" title="Entity memory" right={
          <div className="flex gap-1">{["all", "vehicle", "person", "animal"].map((k) => (
            <button key={k} onClick={() => setKind(k)} className={cn("border px-2 py-0.5 font-mono text-[10px] uppercase",
              kind === k ? "border-brand-fill bg-brand-fill text-white" : "border-line text-muted")}>{k}</button>))}</div>} />
        <Table>
          <thead><tr><Th>Id</Th><Th>Object</Th><Th>Known</Th><Th>Seen</Th><Th>Entries</Th><Th>Minutes per zone</Th><Th>Alerts</Th></tr></thead>
          <tbody>{(ents.data ?? []).filter((e) => kind === "all" || e.object_type === kind).map((e) => (
            <Tr key={e.entity_id}>
              <Td className="font-mono text-brand">{e.entity_id}</Td>
              <Td>{e.label}{e.clothing ? ` · ${e.clothing}` : ""}{e.role ? ` · ${e.role}` : ""}
                {e.possible_match && <div className="font-mono text-[10px] text-brand">possibly = {String(e.possible_match.entity_id)} (soft link)</div>}</Td>
              <Td>{e.known === null || e.known === undefined ? "" : e.known ? "yes" : "no"}</Td>
              <Td className="font-mono text-xs">{hhmm(e.first_seen)}–{hhmm(e.last_seen)} ({e.sightings}x)</Td>
              <Td className="font-mono text-xs">{e.entries.map(hhmm).join(", ")}</Td>
              <Td className="font-mono text-xs">{Object.entries(e.zone_minutes).filter(([, m]) => m >= 1).map(([z, m]) => `${zoneName(z)} ${Math.round(m)}`).join(", ")}</Td>
              <Td className="font-mono text-xs">{e.alert_ids.join(", ")}</Td>
            </Tr>
          ))}</tbody>
        </Table>
      </Card>
    </PageTransition>
  );
}
