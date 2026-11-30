import { Pause, Play } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { VideoFrame, VideoJob } from "@/api/client";
import { BoxOverlay } from "@/components/FrameView";
import { cn } from "@/lib/cn";

/** The original clip, playing, with the YOLO boxes of the analysed frames drawn over it and a timeline of what the
 * pipeline found. The VLM runs on sampled frames (seconds per frame on a 6 GB GPU), so the boxes shown are those of
 * the nearest analysed frame, and the overlay says which one and how far away it is. A recorded clip, replayed:
 * simulated live monitoring, not a live drone stream. */
export interface Seek { t: number; n: number }

const SPEEDS = [0.25, 0.5, 1, 2];
const fmt = (s: number) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${(s % 60).toFixed(1).padStart(4, "0")}`;

export interface TimelineEvent { k: number; t: number; kind: "alert" | "incident" | "detection" | "empty"; text: string }

export function frameEvents(frames: VideoFrame[]): TimelineEvent[] {
  const out: TimelineEvent[] = [];
  frames.forEach((f, k) => {
    const dets = f.detections.map((d) => `${d.entity_id ? `${String(d.entity_id)} ` : ""}${String(d.label)}${d.action ? ` · ${String(d.action)}` : ""}`);
    f.alerts.forEach((a) => out.push({ k, t: f.offset_s, kind: "alert", text: `${a.rule_id} (${a.severity}): ${a.message}` }));
    f.incidents.forEach((i) => out.push({ k, t: f.offset_s, kind: "incident", text: `${i.incident_id} opened · ${i.status.replace(/_/g, " ")}` }));
    if (dets.length) out.push({ k, t: f.offset_s, kind: "detection", text: dets.join(", ") });
    else if (!f.alerts.length) out.push({ k, t: f.offset_s, kind: "empty", text: "nothing detected" });
  });
  return out;
}

const tone = { alert: "bg-sev-critical", incident: "bg-sev-high", detection: "bg-brand", empty: "bg-line-strong" } as const;

export function VideoPlayer({ job, frames, selected, onSelect, seek }: {
  job: VideoJob; frames: VideoFrame[]; selected: number | null; onSelect: (k: number) => void; seek?: Seek | null;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [t, setT] = useState(0);
  const [dur, setDur] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const events = useMemo(() => frameEvents(frames), [frames]);
  const w = frames[0]?.width ?? 1280;
  const h = frames[0]?.height ?? 720;
  const window_s = Math.max(job.every_s / 2, 0.5);

  // nearest analysed frame to the playhead
  let near = -1;
  frames.forEach((f, k) => { if (near < 0 || Math.abs(f.offset_s - t) < Math.abs(frames[near].offset_s - t)) near = k; });
  const delta = near >= 0 ? Math.abs(frames[near].offset_s - t) : Infinity;
  const active = delta <= window_s ? frames[near] : null;

  useEffect(() => { // while it plays, the analysis panel follows the video
    if (playing && active && near !== selected) onSelect(near);
  }, [playing, near, active, selected, onSelect]);

  const go = (sec: number, k?: number) => {
    const v = ref.current;
    if (!v) return;
    v.currentTime = sec;
    setT(sec);
    try { v.pause(); } catch { /* jsdom */ }
    if (k == null) { // a seek from the scrub bar or a link: the analysis panel shows the nearest analysed frame
      let best = -1;
      frames.forEach((f, i) => { if (best < 0 || Math.abs(f.offset_s - sec) < Math.abs(frames[best].offset_s - sec)) best = i; });
      if (best >= 0 && Math.abs(frames[best].offset_s - sec) <= window_s) k = best;
    }
    if (k != null) onSelect(k);
  };
  useEffect(() => { if (seek) go(seek.t); }, [seek?.n]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = () => {
    const v = ref.current;
    if (!v) return;
    if (v.paused) v.play()?.catch(() => undefined); else v.pause();
  };
  const total = dur || Math.max(1, ...frames.map((f) => f.offset_s + 1));
  const wall = (sec: number) => new Date(new Date(job.start).getTime() + sec * 1000).toTimeString().slice(0, 8);

  return (
    <div className="space-y-2">
      <div className="relative border border-fg bg-black shadow-brand" style={{ aspectRatio: `${w} / ${h}` }}>
        <video ref={ref} src={`/videos/${job.job_id}/source.mp4`} className="absolute inset-0 h-full w-full object-contain"
          preload="metadata" playsInline muted aria-label={`recorded clip ${job.source}`}
          onLoadedMetadata={(e) => { setDur(e.currentTarget.duration || 0); e.currentTarget.playbackRate = speed; }}
          onTimeUpdate={(e) => setT(e.currentTarget.currentTime)}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} />
        {active && <BoxOverlay frame={active} className={cn("transition-opacity", delta > 0.3 && "opacity-60")} />}
        <div className="absolute top-2 left-2 flex items-center gap-2 bg-black/70 px-2 py-1 font-mono text-[10px] font-bold uppercase tracking-wider text-fg sm:text-[11px]">
          <span className={cn("size-2 rounded-full", playing ? "animate-pulse bg-sev-critical" : "bg-muted")} aria-hidden />
          Replay · {wall(t)}
        </div>
        <div className="absolute top-2 right-2 bg-black/70 px-2 py-1 font-mono text-[10px] uppercase text-fg sm:text-[11px]" data-testid="overlay-source">
          {active ? `boxes: analysed frame ${active.index} @ ${active.offset_s.toFixed(1)} s${delta > 0.3 ? ` (Δ ${delta.toFixed(1)} s)` : ""}`
            : "between analysed frames"}
        </div>
        <div className="absolute bottom-2 left-2 bg-black/70 px-2 py-1 font-mono text-[10px] uppercase text-muted">
          recorded clip · simulated live monitoring
        </div>
      </div>

      <div className="flex items-center gap-3">
        <button onClick={toggle} aria-label={playing ? "pause" : "play"}
          className="grid size-8 place-items-center border border-line-strong text-fg hover:border-brand">
          {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </button>
        <span className="font-mono text-[11px] tabular-nums text-fg">{fmt(t)} / {fmt(total)}</span>
        {/* the scrub track doubles as the event timeline: one marker per analysed frame */}
        <div className="relative h-6 flex-1 cursor-pointer bg-line/60" role="slider" aria-label="seek" tabIndex={0}
          aria-valuemin={0} aria-valuemax={Math.round(total)} aria-valuenow={Math.round(t)}
          onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); go(((e.clientX - r.left) / r.width) * total); }}
          onKeyDown={(e) => { if (e.key === "ArrowRight") go(Math.min(total, t + 1)); if (e.key === "ArrowLeft") go(Math.max(0, t - 1)); }}>
          <div className="absolute inset-y-0 left-0 bg-brand/25" style={{ width: `${(t / total) * 100}%` }} />
          {frames.map((f, k) => {
            const kind = f.alerts.length ? "alert" : f.incidents.length ? "incident" : f.detections.length ? "detection" : "empty";
            return (
              <button key={f.index} aria-label={`jump to analysed frame ${f.index}`}
                onClick={(e) => { e.stopPropagation(); go(f.offset_s, k); }}
                className={cn("absolute top-0 h-full w-1.5 -translate-x-1/2", tone[kind], selected === k && "ring-2 ring-fg")}
                style={{ left: `${(f.offset_s / total) * 100}%` }} />
            );
          })}
        </div>
        <select aria-label="playback speed" value={speed}
          className="h-8 border border-line-strong bg-canvas px-1 font-mono text-[11px] text-fg"
          onChange={(e) => { const s = +e.target.value; setSpeed(s); if (ref.current) ref.current.playbackRate = s; }}>
          {SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
        </select>
      </div>

      <ol className="max-h-56 divide-y divide-line overflow-y-auto border border-line" aria-label="event timeline">
        {events.map((ev, i) => (
          <li key={i}>
            <button onClick={() => go(ev.t, ev.k)}
              className={cn("flex w-full items-start gap-3 px-3 py-1.5 text-left text-[13px] hover:bg-line/40",
                selected === ev.k && "bg-line/30")}>
              <span className="font-mono text-[11px] tabular-nums text-muted">{fmt(ev.t)} · {wall(ev.t)}</span>
              <span className={cn("mt-1.5 size-2 shrink-0", tone[ev.kind])} aria-hidden />
              <span className={cn(ev.kind === "empty" && "text-muted")}>{ev.text}</span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}
