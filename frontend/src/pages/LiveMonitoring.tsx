import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import { FrameView } from "@/components/FrameView";
import { VideoProcessor } from "@/components/VideoProcessor";
import { SeverityBadge, Tag } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { PageTransition } from "@/components/ui/motion";
import { PageHeader } from "@/components/ui/typography";
import { hhmm, zoneName } from "@/lib/format";
import { useConsole } from "@/lib/store";
import { cn } from "@/lib/cn";

export function LiveMonitoring() {
  const clips = useQuery({ queryKey: ["footage"], queryFn: api.footageClips });
  const [clip, setClip] = useState("person_walking_night");
  const frames = useQuery({ queryKey: ["footage", clip], queryFn: () => api.footage(clip), enabled: !!clip });
  const [i, setI] = useState(0);
  const [playing, setPlaying] = useState(false);
  const feed = useConsole((s) => s.feed);
  const n = frames.data?.length ?? 0;
  useEffect(() => setI(0), [clip]);
  useEffect(() => {
    if (!playing || !n) return;
    const t = setInterval(() => setI((x) => (x + 1) % n), 1600);
    return () => clearInterval(t);
  }, [playing, n]);
  const f = frames.data?.[i];
  const patrol = feed.filter((e) => e.type === "frame" || e.type === "alert").slice(0, 40);
  return (
    <PageTransition>
      <PageHeader eyebrow="Live monitoring" title={<>Eyes on <em>the site</em>.</>}
        lede="Process any clip through the real stack and watch each frame come back with detections, tracking ids, the VLM's description and any alert. Below it, the hand-labelled evaluation clips replayed from cached model outputs." />

      <VideoProcessor />

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.14em] text-brand">
          <span className="size-1.5 bg-brand" aria-hidden />Labelled evaluation clips · cached outputs
        </div>
        <div className="flex flex-wrap gap-2">
          {(clips.data ?? []).map((c) => (
            <button key={c.clip} onClick={() => setClip(c.clip)} className={cn("border px-3 py-1.5 font-mono text-[11px] font-bold uppercase",
              c.clip === clip ? "border-brand-fill bg-brand-fill text-white" : "border-line text-muted hover:text-fg")}>
              {c.clip.replace(/_/g, " ")}
            </button>
          ))}
        </div>
      </div>

      {!f ? <p className="text-muted">{clips.data?.length === 0 ? "No cached footage found." : "Loading frames…"}</p> : (
        <div className="grid gap-6 xl:grid-cols-[1.6fr_1fr]">
          <div>
            <FrameView frame={f} hud={{ zone: clips.data?.find((c) => c.clip === clip)?.zone ?? "", index: i + 1, total: n }} />
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <Button size="sm" variant="secondary" aria-label="previous frame" onClick={() => setI((i - 1 + n) % n)}><ChevronLeft className="size-4" /></Button>
              <Button size="sm" onClick={() => setPlaying(!playing)}>{playing ? <Pause className="size-4" /> : <Play className="size-4" />}{playing ? "Pause" : "Play"}</Button>
              <Button size="sm" variant="secondary" aria-label="next frame" onClick={() => setI((i + 1) % n)}><ChevronRight className="size-4" /></Button>
              <div className="flex gap-1">
                {frames.data?.map((x, k) => (
                  <button key={x.name} aria-label={`frame ${k + 1}`} onClick={() => setI(k)}
                    className={cn("h-3 w-6 border", k === i ? "border-brand bg-brand" : x.alerts.length ? "border-sev-high bg-sev-high/40" : "border-line")} />
                ))}
              </div>
              <span className="font-mono text-[11px] text-muted">frame {i + 1}/{n} · {f.name}</span>
            </div>
          </div>

          <div className="space-y-4">
            <Card>
              <CardHeader index="01" title="AI description" right={<Tag>qwen2.5-vl 3b · {f.vlm_latency_s ?? "?"} s</Tag>} />
              <CardBody className="text-sm leading-relaxed text-fg/90">{f.caption}</CardBody>
            </Card>
            <Card>
              <CardHeader index="02" title="Detections & tracking" right={<Tag>{f.boxes.length} yolo boxes</Tag>} />
              <CardBody className="space-y-2">
                {f.detections.length === 0 && <p className="text-sm text-muted">Nothing parsed from this frame.</p>}
                {f.detections.map((d, k) => (
                  <div key={k} className="flex items-center justify-between gap-2 border-b border-line/60 pb-2 last:border-0">
                    <div>
                      <span className="font-mono text-xs font-bold text-brand">{String(d.entity_id ?? "")}</span>{" "}
                      <span className="text-sm">{String(d.label)}{d.action ? ` · ${d.action}` : ""}</span>
                    </div>
                    <span className={cn("font-mono text-[10px] uppercase", d.verified ? "text-ok" : "text-muted")}>
                      {d.source === "detector" ? "YOLO only (VLM missed)" : d.verified ? "VLM + YOLO agree" : "VLM only"}
                    </span>
                  </div>
                ))}
              </CardBody>
            </Card>
            <Card tone={f.alerts.length ? "alert" : "dark"}>
              <CardHeader index="03" title="Alerts on this frame" />
              <CardBody className="space-y-2">
                {f.alerts.length === 0 && <p className="text-sm text-muted">None. Non-critical alerts wait for a second sighting or detector agreement.</p>}
                {f.alerts.map((a) => (
                  <div key={String(a.alert_id)}><SeverityBadge severity={String(a.severity)} /> <span className="text-sm">{String(a.message)}</span></div>
                ))}
              </CardBody>
            </Card>
            <Card tone="flat">
              <CardBody className="font-mono text-[11px]">
                <span className="text-muted">HAND-LABELLED GROUND TRUTH · </span>
                <b>{f.truth.person ? "1 person" : ""}{f.truth.person && f.truth.vehicle ? " · " : ""}{f.truth.vehicle ? `${f.truth.vehicle} vehicle(s)` : ""}{!f.truth.person && !f.truth.vehicle ? "nothing discernible" : ""}</b>
                {f.truth.note ? <span className="text-muted"> · {String(f.truth.note)}</span> : null}
              </CardBody>
            </Card>
          </div>
        </div>
      )}

      <Card className="mt-8">
        <CardHeader index="04" title="Patrol stream" right={<span className="font-mono text-[10px] text-muted">simulated day, live from the backend</span>} />
        <CardBody className="max-h-72 overflow-auto font-mono text-[12px]">
          {patrol.length === 0 && <p className="font-sans text-sm text-muted">Start the replay to see frames arrive.</p>}
          {patrol.map((e) => e.type === "frame" ? (
            <div key={e.seq} className="flex gap-3 border-b border-line/40 py-1">
              <span className="w-12 text-muted">{hhmm(e.data.ts)}</span>
              <span className="w-28 truncate text-muted">{zoneName(e.data.zone)}</span>
              <span className="w-24 text-muted">{Math.round(e.data.altitude_m)} m · {Math.round(e.data.battery_pct)}%</span>
              <span className="flex-1 truncate">{e.data.logs.join(" · ") || e.data.description}</span>
            </div>
          ) : e.type === "alert" ? (
            <div key={e.seq} className="flex gap-3 border-b border-line/40 bg-sev-critical/10 py-1">
              <span className="w-12 text-muted">{hhmm(e.data.timestamp)}</span>
              <SeverityBadge severity={e.data.severity} /><span className="flex-1 truncate">{e.data.message}</span>
            </div>
          ) : null)}
        </CardBody>
      </Card>
    </PageTransition>
  );
}
