import type { FootageFrame } from "@/api/client";

/** A real frame with the YOLOv8n boxes drawn over it. A box is labelled with its tracking id when the pairing
 * is unambiguous (one box and one parsed detection of that class), the same rule the backend fusion uses. */
export interface Hud { zone: string; index: number; total: number; altitude_m?: number }

const hudCls = "absolute bg-black/70 px-2 py-1 font-mono text-[10px] font-bold uppercase tracking-wider text-fg sm:text-[11px]";

export function FrameView({ frame, hud }: { frame: FootageFrame; hud?: Hud }) {
  return (
    <div className="relative border border-fg bg-black shadow-brand">
      <img src={frame.image_url} alt={`frame ${frame.name}`} className="block h-auto w-full" />
      <BoxOverlay frame={frame} />
      {hud && (
        <>
          <div className={`${hudCls} top-2 left-2 flex items-center gap-2`}>
            <span className="size-2 animate-pulse rounded-full bg-sev-critical" aria-hidden />REC · {frame.ts.slice(11, 19)}
          </div>
          <div className={`${hudCls} top-2 right-2`}>Frame {hud.index}/{hud.total}</div>
          <div className={`${hudCls} bottom-2 left-2`}>{hud.zone.replace(/_/g, " ")}{hud.altitude_m ? ` · alt ${hud.altitude_m} m` : ""}</div>
          <div className={`${hudCls} bottom-2 right-2`}>
            VLM {frame.vlm_latency_s ?? "?"} s · YOLO {frame.boxes.length} box{frame.boxes.length === 1 ? "" : "es"}
          </div>
        </>
      )}
    </div>
  );
}

type BoxFrame = Pick<FootageFrame, "width" | "height" | "boxes" | "detections">;

/** The YOLO boxes of one analysed frame, in that frame's pixel space (also drawn over the playing video). */
export function BoxOverlay({ frame, className = "" }: { frame: BoxFrame; className?: string }) {
  const w = frame.width ?? 1280;
  const h = frame.height ?? 720;
  const byClass = (cls: string) => frame.detections.filter((d) => d.object_type === cls);
  return (
    <svg viewBox={`0 0 ${w} ${h}`} className={`absolute inset-0 h-full w-full ${className}`} preserveAspectRatio="none" aria-hidden>
      {frame.boxes.map((b, i) => {
        const [x1, y1, x2, y2] = b.box as number[];
        const cls = String(b.cls);
        const dets = byClass(cls);
        const boxes = frame.boxes.filter((o) => o.cls === cls);
        const id = dets.length === 1 && boxes.length === 1 ? dets[0].entity_id : null;
        const color = cls === "person" ? "#ec7d42" : "#72a899";
        const label = `${id ? `${id} · ` : ""}${b.raw} ${Math.round(Number(b.conf) * 100)}%`;
        const lw = label.length * (w / 110);
        const lx = Math.max(0, Math.min(x1, w - lw));  // keep the label inside the frame
        return (
          <g key={i}>
            <rect x={x1} y={y1} width={x2 - x1} height={y2 - y1} fill="none" stroke={color} strokeWidth={Math.max(2, w / 400)} />
            <rect x={lx} y={Math.max(0, y1 - w / 45)} width={lw} height={w / 45} fill={color} />
            <text x={lx + w / 300} y={Math.max(w / 60, y1 - w / 160)} fontFamily="Geist Mono, monospace"
              fontSize={w / 70} fontWeight={700} fill="#111111">{label}</text>
          </g>
        );
      })}
    </svg>
  );
}
