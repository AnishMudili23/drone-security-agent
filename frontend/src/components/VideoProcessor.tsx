import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Film, Play, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, errorText, type VideoFrame } from "@/api/client";
import { VideoPlayer, type Seek } from "@/components/VideoPlayer";
import { SeverityBadge, StatusBadge, Tag } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { cn } from "@/lib/cn";
import { zoneName } from "@/lib/format";
import { useConsole } from "@/lib/store";

const field = "h-9 border border-line-strong bg-canvas px-2 font-mono text-[12px] text-fg focus:border-brand focus:outline-none";
const ZONES = ["main_gate", "driveway", "front_door", "garage", "backyard", "perimeter_fence", "parking_lot", "warehouse"];

/** Any clip, processed live through the real stack: YOLOv8n -> Qwen2.5-VL -> parser, fusion, tracker, rules, index,
 * incident team. Each finished frame arrives over the event stream and is drawn with its boxes and tracking ids. */
export function VideoProcessor() {
  const qc = useQueryClient();
  const toast = useConsole((s) => s.toast);
  const sources = useQuery({ queryKey: ["videos", "sources"], queryFn: api.videoSources });
  const demo = useQuery({ queryKey: ["health"], queryFn: api.health }).data?.demo_replay ?? false;
  const jobs = useQuery({ queryKey: ["videos"], queryFn: api.videoJobs });
  const [params] = useSearchParams();  // /live?video=VID-…&t=8 (from an incident's "watch the footage")
  const [jobId, setJobId] = useState<string | null>(params.get("video"));
  const current = jobId ?? jobs.data?.[0]?.job_id ?? null;
  const job = useQuery({ queryKey: ["video", current], queryFn: () => api.videoJob(current!), enabled: !!current,
    refetchInterval: (q) => (q.state.data?.status === "running" || q.state.data?.status === "queued" ? 3000 : false) });
  const [form, setForm] = useState({ source: "", every_s: 4, max_frames: 6, zone: "main_gate", night: true });
  const [sel, setSel] = useState<number | null>(null);
  const [seek, setSeek] = useState<Seek | null>(params.get("t") != null ? { t: Number(params.get("t")), n: 1 } : null);
  const select = useCallback((k: number) => setSel(k), []);
  const jump = (k: number, f: VideoFrame) => { setSel(k); setSeek((p) => ({ t: f.offset_s, n: (p?.n ?? 0) + 1 })); };
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!form.source && sources.data?.length) {
      const pick = sources.data.find((s) => s.name === "person_walking_night.mp4") ?? sources.data[0];
      setForm((f) => ({ ...f, source: pick.name }));
    }
  }, [sources.data, form.source]);

  const start = useMutation({
    mutationFn: () => api.startVideo({ source: form.source, every_s: form.every_s, max_frames: form.max_frames,
      zone: form.zone, start: form.night ? "2026-11-25T23:40:00" : "2026-11-25T14:00:00" }),
    onSuccess: (j) => { setJobId(j.job_id); setSel(null); qc.invalidateQueries({ queryKey: ["videos"] }); },
    onError: (e) => toast({ tone: "critical", title: "Could not start", body: errorText(e) }),
  });
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadVideo(f),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["videos", "sources"] }); setForm((f) => ({ ...f, source: r.name }));
      toast({ tone: "ok", title: "Uploaded", body: r.name }); },
    onError: (e) => toast({ tone: "critical", title: "Upload failed", body: errorText(e) }),
  });

  const j = job.data;
  const frames = j?.frames ?? [];
  const shown: VideoFrame | undefined = sel != null ? frames[sel] : frames[frames.length - 1];
  const running = j?.status === "running" || j?.status === "queued";
  const pct = j?.total ? (j.done / j.total) * 100 : 0;
  return (
    <Card className="mb-8">
      <CardHeader index="00" title="Process a video" right={<span className="font-mono text-[10px] text-muted">
        YOLOv8n → Qwen2.5-VL → tracking → rules → agents</span>} />
      <CardBody className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="grid gap-1 font-mono text-[10px] uppercase tracking-wider text-muted">Clip
            <select aria-label="clip" className={cn(field, "min-w-[240px]")} value={form.source}
              onChange={(e) => setForm({ ...form, source: e.target.value })}>
              {(sources.data ?? []).map((s) => (
                <option key={s.name} value={s.name}>{s.name}{s.duration_s ? ` · ${s.duration_s}s` : ""}{s.uploaded ? " · uploaded" : ""}</option>
              ))}
            </select>
          </label>
          <label className="grid gap-1 font-mono text-[10px] uppercase tracking-wider text-muted">Sample every
            <select aria-label="sample every" className={field} value={form.every_s} onChange={(e) => setForm({ ...form, every_s: +e.target.value })}>
              {[1, 2, 4, 6].map((v) => <option key={v} value={v}>{v} s</option>)}
            </select>
          </label>
          <label className="grid gap-1 font-mono text-[10px] uppercase tracking-wider text-muted">Max frames
            <select aria-label="max frames" className={field} value={form.max_frames} onChange={(e) => setForm({ ...form, max_frames: +e.target.value })}>
              {[3, 6, 10, 15].map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </label>
          <label className="grid gap-1 font-mono text-[10px] uppercase tracking-wider text-muted">Zone
            <select aria-label="zone" className={field} value={form.zone} onChange={(e) => setForm({ ...form, zone: e.target.value })}>
              {ZONES.map((z) => <option key={z} value={z}>{zoneName(z)}</option>)}
            </select>
          </label>
          <label className="grid gap-1 font-mono text-[10px] uppercase tracking-wider text-muted">Time of day
            <select aria-label="time of day" className={field} value={form.night ? "night" : "day"}
              onChange={(e) => setForm({ ...form, night: e.target.value === "night" })}>
              <option value="night">night · 23:40</option><option value="day">day · 14:00</option>
            </select>
          </label>
          <Button onClick={() => start.mutate()} disabled={!form.source || start.isPending}>
            <Play className="size-4" />Process
          </Button>
          <input ref={fileRef} type="file" accept="video/mp4" className="hidden" aria-label="upload video"
            onChange={(e) => e.target.files?.[0] && upload.mutate(e.target.files[0])} />
          {!demo && (
            <Button variant="secondary" onClick={() => fileRef.current?.click()} disabled={upload.isPending}>
              <Upload className="size-4" />Upload .mp4
            </Button>
          )}
        </div>
        <p className="text-[12px] text-muted">
          {demo ? "Hosted demo: each frame's VLM caption and YOLO boxes are replayed from a recorded run on an RTX 3050; everything after them runs live here. " : ""}
          The VLM takes ~5–12 s per frame on a 6 GB GPU, so frames are sampled (not 30 fps). Clips carry no telemetry:
          zone and time of day say which part of the property and hour the clip stands for. Alerts open real incidents.
        </p>

        {j && (
          <div className="space-y-3 border-t border-dotted border-line-strong pt-4">
            <div className="flex flex-wrap items-center gap-3">
              <Film className="size-4 text-brand" aria-hidden />
              <span className="font-mono text-xs text-fg">{j.job_id} · {j.source}</span>
              <Tag>{j.status}</Tag>
              <span className="font-mono text-[11px] text-muted">{j.stage}</span>
              {j.status === "done" && <span className="font-mono text-[11px] text-muted">{j.done} frames in {j.seconds}s</span>}
              {j.annotated && (
                <a href={`/videos/${j.job_id}/annotated.mp4`} className="ml-auto inline-flex items-center gap-1 font-mono text-[11px] uppercase text-brand hover:underline">
                  <Download className="size-3.5" />annotated video
                </a>
              )}
            </div>
            <div className="h-1.5 w-full bg-line" role="progressbar" aria-valuenow={Math.round(pct)} aria-label="processing progress">
              <div className={cn("h-full origin-left bg-brand transition-[width] duration-500", running && "animate-pulse")}
                style={{ width: `${pct}%` }} />
            </div>
            {j.error && <p className="text-sm text-sev-critical">{j.error}</p>}
            {j.summary && (
              <div className="border border-paper-line bg-paper px-4 py-3 text-paper-fg">
                <span className="mr-2 font-mono text-[11px] font-semibold uppercase tracking-[0.14em] text-brand-ink">■ Video summary</span>
                <span className="font-display text-[16px] leading-relaxed">{j.summary_llm || j.summary}</span>
                {j.summary_llm && <div className="mt-1 font-mono text-[10px] text-paper-body">LLM rewrite of: {j.summary}</div>}
              </div>
            )}

            {shown ? (
              <div className="grid gap-4 xl:grid-cols-[1.5fr_1fr]">
                <div>
                  <VideoPlayer job={j} frames={frames} selected={sel ?? frames.length - 1} onSelect={select} seek={seek} />
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {frames.map((f, k) => (
                      <button key={f.index} onClick={() => jump(k, f)} aria-label={`processed frame ${f.index}`}
                        className={cn("relative h-12 w-20 overflow-hidden border",
                          (sel ?? frames.length - 1) === k ? "border-brand" : f.alerts.length ? "border-sev-high" : "border-line")}>
                        <img src={f.image_url} alt="" className="h-full w-full object-cover opacity-80" />
                        <span className="absolute bottom-0 left-0 bg-canvas/80 px-1 font-mono text-[9px] text-fg">{f.index}</span>
                      </button>
                    ))}
                    {running && Array.from({ length: Math.max(0, j.total - frames.length) }).map((_, k) => (
                      <span key={`p${k}`} className="h-12 w-20 animate-pulse border border-dashed border-line" />
                    ))}
                  </div>
                </div>
                <div className="space-y-3">
                  <div className="font-mono text-[10px] uppercase tracking-wider text-brand">
                    AI analysis · frame {shown.index}/{j.total || frames.length} · {shown.offset_s.toFixed(1)} s · {shown.ts.slice(11, 19)} · {zoneName(j.zone)}
                  </div>
                  <div className="border border-line bg-canvas p-3">
                    <div className="mb-1 font-mono text-[10px] uppercase tracking-wider text-muted">AI description</div>
                    <p className="text-sm leading-relaxed">{shown.caption}</p>
                  </div>
                  <div className="border border-line bg-canvas p-3">
                    <div className="mb-2 font-mono text-[10px] uppercase tracking-wider text-muted">Detections & tracking</div>
                    {shown.detections.length === 0 && <p className="text-sm text-muted">Nothing parsed.</p>}
                    {shown.detections.map((d, k) => (
                      <div key={k} className="flex justify-between gap-2 py-0.5 text-sm">
                        <span><b className="font-mono text-brand">{String(d.entity_id ?? "")}</b> {String(d.label)}{d.action ? ` · ${String(d.action)}` : ""}</span>
                        <span className={cn("font-mono text-[10px] uppercase", d.verified ? "text-ok" : "text-muted")}>
                          {d.source === "detector" ? "YOLO only" : d.verified ? "VLM + YOLO" : "VLM only"}
                        </span>
                      </div>
                    ))}
                  </div>
                  <div className={cn("border p-3", shown.alerts.length ? "border-sev-critical/70" : "border-line")}>
                    <div className="mb-2 font-mono text-[10px] uppercase tracking-wider text-muted">Alerts · incidents</div>
                    {shown.alerts.length === 0 && <p className="text-sm text-muted">No alert on this frame.</p>}
                    {shown.alerts.map((a) => (
                      <div key={a.alert_id} className="py-0.5 text-sm"><SeverityBadge severity={a.severity} /> {a.message}</div>
                    ))}
                    {shown.incidents.map((i) => (
                      <Link key={i.incident_id} to={`/incidents/${i.incident_id}`} className="mt-2 flex items-center gap-2 text-sm hover:underline">
                        <StatusBadge status={i.status} /><span className="font-mono text-[11px]">{i.incident_id} →</span>
                      </Link>
                    ))}
                  </div>
                  <div className="grid grid-cols-3 gap-2 font-mono text-[11px]">
                    <div><div className="text-muted">YOLO</div><b>{shown.timings.yolo_s}s</b></div>
                    <div><div className="text-muted">VLM</div><b>{shown.timings.vlm_s}s</b></div>
                    <div><div className="text-muted">PIPELINE</div><b>{Math.round(shown.timings.pipeline_s * 1000)} ms</b></div>
                  </div>
                </div>
              </div>
            ) : running ? <p className="font-mono text-xs text-brand animate-pulse">Waiting for the first processed frame…</p> : null}
          </div>
        )}

        {(jobs.data?.length ?? 0) > 1 && (
          <div className="flex flex-wrap gap-2 border-t border-dotted border-line-strong pt-3">
            <span className="font-mono text-[10px] uppercase tracking-wider text-muted">Processed:</span>
            {jobs.data!.map((x) => (
              <button key={x.job_id} onClick={() => { setJobId(x.job_id); setSel(null); }}
                className={cn("border px-2 py-0.5 font-mono text-[10.5px]", x.job_id === current ? "border-brand text-brand" : "border-line text-muted hover:text-fg")}>
                {x.source} · {x.done}/{x.total} · {x.status}
              </button>
            ))}
          </div>
        )}
      </CardBody>
    </Card>
  );
}
