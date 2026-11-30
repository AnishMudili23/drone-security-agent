"""Video processing jobs: any clip, processed frame by frame through the real stack, streamed to the console.

A job samples frames from a video (OpenCV), and for each frame runs YOLOv8n, Qwen2.5-VL and then the SAME
pipeline as every other input (parser, fusion, tracker, rules, index, incident team), through State.ingest. So a
clip's alerts open real incidents that wait for approval, and its frames are searchable and answerable.

Each finished frame is published on the /ws event stream ("video" events) with its boxes, tracking ids, caption,
alerts and per-stage timings; the console draws the overlay. At the end an annotated MP4 (boxes + HUD burned in)
is written for download. Jobs run one at a time: the 6 GB GPU serves one VLM call at a time.

Models are injected (captioner_factory / detector_factory), so the offline tests run with fakes.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from .config import RUNTIME_DIR
from .models import Frame, Telemetry
from .video_source import extract_video_frames

JOBS_DIR = RUNTIME_DIR / "video_jobs"


def _default_captioner():
    from .perception import VLMCaptioner
    return VLMCaptioner()


def _default_detector():
    try:
        from .perception.detector import YOLODetector
        return YOLODetector()
    except Exception:  # ultralytics / weights missing -> VLM only
        return None


class VideoJobs:
    def __init__(self, state_getter: Callable[[], Any], root: Path | None = None,
                 captioner_factory: Callable[[], Any] | None = None, detector_factory: Callable[[], Any] | None = None):
        self.state = state_getter
        self.root = Path(root or JOBS_DIR)
        self.captioner_factory = captioner_factory or _default_captioner
        self.detector_factory = detector_factory or _default_detector
        self.jobs: dict[str, dict[str, Any]] = {}
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._models: tuple | None = None

    # ---- public -------------------------------------------------------------------------------------
    def submit(self, path: Path, name: str, every_s: float = 4.0, max_frames: int = 8, zone: str = "main_gate",
               start: datetime | None = None) -> dict[str, Any]:
        jid = f"VID-{uuid.uuid4().hex[:6]}"
        job = {"job_id": jid, "source": name, "status": "queued", "every_s": every_s, "max_frames": max_frames,
               "zone": zone, "start": (start or datetime.now().replace(microsecond=0)).isoformat(),
               "total": 0, "done": 0, "stage": "queued", "frames": [], "alerts": [], "incidents": [],
               "error": None, "created": datetime.now().isoformat(timespec="seconds"), "finished": None,
               "annotated": False, "seconds": 0.0}
        with self._lock:
            self.jobs[jid] = job
        self._q.put((jid, Path(path)))
        self._ensure_worker()
        self._emit(job)
        return job

    def summary(self, job: dict) -> dict:
        return {k: v for k, v in job.items() if k != "frames"}

    def wait(self, jid: str, timeout: float = 60) -> dict:
        """Block until a job finishes (tests and scripts)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.jobs[jid]["status"] in ("done", "failed"):
                return self.jobs[jid]
            time.sleep(0.05)
        raise TimeoutError(jid)

    # ---- worker -------------------------------------------------------------------------------------
    def _ensure_worker(self):
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._loop, name="video-jobs", daemon=True)
            self._worker.start()

    def _loop(self):
        while True:
            jid, path = self._q.get()
            try:
                self._run(self.jobs[jid], path)
            except Exception as e:  # noqa: BLE001 - a broken clip must not kill the worker
                job = self.jobs[jid]
                job.update(status="failed", stage="failed", error=f"{type(e).__name__}: {e}",
                           finished=datetime.now().isoformat(timespec="seconds"))
                self._emit(job)
            finally:
                self._q.task_done()

    def _models_once(self):
        if self._models is None:
            self._models = (self.captioner_factory(), self.detector_factory())
        return self._models

    def _emit(self, job: dict, frame: dict | None = None):
        try:
            self.state().emit("video", {**self.summary(job), **({"frame": frame} if frame else {})})
        except Exception:
            pass

    def _run(self, job: dict, path: Path):
        jdir = self.root / job["job_id"]
        job.update(status="running", stage="sampling frames")
        self._emit(job)
        t_job = time.perf_counter()
        samples = extract_video_frames(path, jdir / "frames", job["every_s"], job["max_frames"])
        job["total"] = len(samples)
        if not samples:
            raise ValueError("no frames could be read from the video")
        captioner, detector = self._models_once()
        s = self.state()
        cfg = s.cfg
        start = datetime.fromisoformat(job["start"])
        route = ", ".join(cfg.zone_display(z) for z in cfg.patrol_route)
        for n, (offset, img) in enumerate(samples, start=1):
            ts = start + timedelta(seconds=offset)
            for m in (captioner, detector):  # replayed outputs (hosted demo) are looked up by clip and moment
                if hasattr(m, "bind"):
                    m.bind(path.name, offset)
            job["stage"] = f"frame {n}/{len(samples)}: object detector"
            self._emit(job)
            t0 = time.perf_counter()
            visual = None
            if detector is not None:
                try:
                    visual = detector.detect(img)
                except Exception as e:  # noqa: BLE001
                    visual = None
                    job.setdefault("warnings", []).append(f"detector: {e}")
            t_yolo = time.perf_counter() - t0
            job["stage"] = f"frame {n}/{len(samples)}: vision-language model"
            self._emit(job)
            t1 = time.perf_counter()
            try:
                caption = captioner.describe(img, context=f"Property zones: {route}")["caption_for_parser"]
            except Exception as e:  # noqa: BLE001 - VLM down: the frame is still logged, and says so
                caption = "Frame unreadable (VLM error)"
                job.setdefault("warnings", []).append(f"vlm: {e}")
            t_vlm = time.perf_counter() - t1
            job["stage"] = f"frame {n}/{len(samples)}: tracking, rules, agents"
            self._emit(job)
            t2 = time.perf_counter()
            lat, lon = cfg.zone_coords(job["zone"])
            tel = Telemetry(ts, lat, lon, 50.0, s.drone.state.battery_pct, 0.0, job["zone"])
            frame = Frame(s.next_id, ts, f"Frame {n}: {caption}", tel, image_path=str(img), source="vlm",
                          visual=json.loads(json.dumps(visual)) if visual else None)
            out = s.ingest(frame)
            t_pipe = time.perf_counter() - t2
            h, w = _size(img)
            rec = {"index": n, "name": img.name, "image_url": f"/videos/{job['job_id']}/frames/{n}.jpg",
                   "width": w, "height": h, "ts": ts.isoformat(), "offset_s": round(offset, 2), "caption": caption,
                   "boxes": [{k: o[k] for k in ("cls", "raw", "conf", "box")} for o in (visual or {}).get("objects", [])],
                   "detections": out.get("detections", []), "alerts": out["alerts"],
                   "incidents": [{"incident_id": i["incident_id"], "status": i["status"]} for i in out["incidents"]],
                   "timings": {"yolo_s": round(t_yolo, 2), "vlm_s": round(t_vlm, 2), "pipeline_s": round(t_pipe, 3)}}
            job["frames"].append(rec)
            job["alerts"] += [{"alert_id": a["alert_id"], "rule_id": a["rule_id"], "severity": a["severity"],
                               "message": a["message"]} for a in out["alerts"]]
            job["incidents"] += rec["incidents"]
            job["done"] = n
            self._emit(job, rec)
        job["stage"] = "writing annotated video"
        self._emit(job)
        job["annotated"] = _write_annotated(job, jdir)
        job["summary"] = summarize_job(job, cfg)
        llm = getattr(s, "llm", None)
        if llm is not None:  # optional fluent rewrite of the same facts; the deterministic sentence stays
            job["stage"] = "summarising"
            self._emit(job)
            try:
                job["summary_llm"] = llm.invoke(
                    "Rewrite as ONE sentence (max 40 words) for a security operator. Use only these facts, keep "
                    f"times and ids: {job['summary']}").content.strip()
            except Exception:  # noqa: BLE001 - the deterministic summary is enough
                pass
        job.update(status="done", stage="done", seconds=round(time.perf_counter() - t_job, 1),
                   finished=datetime.now().isoformat(timespec="seconds"))
        self._emit(job)


def summarize_job(job: dict, cfg) -> str:
    """One-sentence summary of a processed video, built only from the job's own results (bonus: video
    summarisation). Every number in it can be traced to a frame record."""
    frames = job["frames"]
    if not frames:
        return "No frames were processed."
    span = frames[-1]["offset_s"] - frames[0]["offset_s"]
    ids: dict[str, set] = {}
    for f in frames:
        for d in f["detections"]:
            if d.get("entity_id"):
                ids.setdefault(d["object_type"], set()).add(d["entity_id"])
    seen = [f"{len(v)} {k if len(v) == 1 else (k + 's' if k != 'person' else 'people')} ({', '.join(sorted(v))})"
            for k, v in sorted(ids.items())]
    unreadable = sum("unreadable" in f["caption"] for f in frames)
    parts = [f"In {span:.0f} s of '{job['source']}' ({len(frames)} frames sampled every {job['every_s']:g} s, treated as "
             f"{cfg.zone_display(job['zone'])} at {job['start'][11:16]}), the drone saw "
             + (", ".join(seen) if seen else "no people or vehicles")]
    if job["alerts"]:
        rules = sorted({f"{a['rule_id']} ({a['severity']})" for a in job["alerts"]})
        parts.append(f"{len(job['alerts'])} alert{'s' if len(job['alerts']) != 1 else ''} {'were' if len(job['alerts']) != 1 else 'was'} "
                     f"raised ({', '.join(rules)})")
        pending = [i["incident_id"] for i in job["incidents"] if i["status"] == "awaiting_approval"]
        if pending:
            parts.append(f"{', '.join(pending)} {'is' if len(pending) == 1 else 'are'} waiting for human approval")
    else:
        parts.append("no alert was raised")
    if unreadable:
        parts.append(f"{unreadable} frame{'s' if unreadable != 1 else ''} could not be read by the VLM")
    return "; ".join(parts) + "."


def _size(img: Path) -> tuple[int | None, int | None]:
    try:
        import cv2
        im = cv2.imread(str(img))
        return (im.shape[0], im.shape[1]) if im is not None else (None, None)
    except Exception:
        return None, None


def _write_annotated(job: dict, jdir: Path) -> bool:
    """Boxes, tracking ids and a HUD burned into each processed frame, 1 s per sampled frame (MPEG-4)."""
    try:
        import cv2
    except ImportError:
        return False
    frames = job["frames"]
    if not frames:
        return False
    first = cv2.imread(str(jdir / "frames" / frames[0]["name"]))
    if first is None:
        return False
    h, w = first.shape[:2]
    out = cv2.VideoWriter(str(jdir / "annotated.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 1.0, (w, h))
    orange, white = (40, 91, 217), (240, 240, 240)
    for f in frames:
        im = cv2.imread(str(jdir / "frames" / f["name"]))
        if im is None:
            continue
        by_cls: dict[str, list] = {}
        for d in f["detections"]:
            by_cls.setdefault(d["object_type"], []).append(d)
        for b in f["boxes"]:
            x1, y1, x2, y2 = b["box"]
            same = [o for o in f["boxes"] if o["cls"] == b["cls"]]
            dets = by_cls.get(b["cls"], [])
            label = (f"{dets[0]['entity_id']} " if len(dets) == 1 and len(same) == 1 and dets[0].get("entity_id") else "") \
                + f"{b['raw']} {int(b['conf'] * 100)}%"
            cv2.rectangle(im, (x1, y1), (x2, y2), orange, 2)
            cv2.putText(im, label, (x1, max(16, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, orange, 2)
        hud = f"REC {f['ts'][11:19]}  frame {f['index']}/{len(frames)}  {job['zone']}  VLM {f['timings']['vlm_s']}s"
        cv2.rectangle(im, (0, 0), (w, 28), (0, 0, 0), -1)
        cv2.putText(im, hud, (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.55, white, 1)
        for k, a in enumerate(f["alerts"][:2]):
            cv2.rectangle(im, (0, h - 30 * (k + 1)), (w, h - 30 * k), (0, 0, 0), -1)
            cv2.putText(im, f"ALERT [{a['severity'].upper()}] {a['message'][:90]}", (8, h - 30 * k - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.5, orange, 1)
        out.write(im)
    out.release()
    return (jdir / "annotated.mp4").exists()
