"""End-to-end acceptance test: one uninterrupted run from real video to a question about what happened.

    python scripts/acceptance_e2e.py [--clip data/samples/videos/person_walking_night.mp4]   -> docs/ACCEPTANCE.md

Live models (Ollama: qwen2.5vl:3b, qwen2.5:7b-instruct) and YOLOv8n. Stages, each with a pass/fail check:

  1 telemetry      simulated drone telemetry attached to every sampled frame (night, main gate)
  2 video          OpenCV samples frames from a real clip
  3 perception     Qwen2.5-VL captions + YOLOv8n boxes, fused
  4 tracking       detections get persistent entity ids
  5 indexing       every frame in SQLite/FTS5 (+ Chroma) and findable by meaning
  6 alert          the deterministic rules raise a person alert at night
  7 agents         the LangGraph team investigates: parallel gather, analyst, safety capability + plan check
  8 human          the graph pauses for a human; the service "restarts"; the approval resumes it (durable)
  9 safety+action  pre-flight re-check, then the drone API executes the flight plan
 10 memory         the incident outcome is stored with the frames
 11 Q&A            the live LLM agent explains the alert and reports the drone's response from that memory
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from drone_agent.agent import SecurityAnalystAgent  # noqa: E402
from drone_agent.config import RUNTIME_DIR, PropertyConfig, settings  # noqa: E402
from drone_agent.drone_api import FLIGHT_COMMANDS, DroneControlAPI  # noqa: E402
from drone_agent.index import FrameIndex  # noqa: E402
from drone_agent.llm import get_llm  # noqa: E402
from drone_agent.multi_agent import IncidentResponder, should_open_incident, sqlite_checkpointer  # noqa: E402
from drone_agent.perception import VLMCaptioner  # noqa: E402
from drone_agent.pipeline import SecurityPipeline  # noqa: E402
from drone_agent.video_source import extract_video_frames, vlm_frames  # noqa: E402

OUT = ROOT / "docs" / "ACCEPTANCE.md"


class Stages:
    def __init__(self):
        self.rows, self.t = [], time.perf_counter()

    def check(self, n, name, ok, detail, dt=None):
        dt = (time.perf_counter() - self.t) if dt is None else dt
        self.rows.append((n, name, bool(ok), detail, dt))
        print(f"{n:>2} {'PASS' if ok else 'FAIL'} {name:14s} {dt:6.1f}s  {detail}")
        self.t = time.perf_counter()
        return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clip", default=str(ROOT / "data/samples/videos/person_walking_night.mp4"))
    ap.add_argument("--every", type=float, default=4)
    ap.add_argument("--max-frames", type=int, default=6)
    args = ap.parse_args()
    cfg = PropertyConfig.load()
    st = Stages()
    started = datetime.now()

    # 2 video
    samples = extract_video_frames(args.clip, RUNTIME_DIR / "acceptance_frames", args.every, args.max_frames)
    st.check(2, "video", len(samples) >= 3, f"{len(samples)} frames sampled every {args.every:g} s from {Path(args.clip).name}")

    # 3 perception (VLM + YOLO), 1 telemetry, 4 tracking, 5 indexing, 6 alert, 7 agents - frame by frame
    try:
        from drone_agent.index import VectorIndex
        vector = VectorIndex(None, collection=f"acceptance_{int(time.time())}")
    except Exception:
        vector = None
    p = SecurityPipeline(cfg, index=FrameIndex(vector=vector))
    drone = DroneControlAPI(cfg)
    db = Path(tempfile.mkdtemp()) / "incidents.db"
    responder = IncidentResponder(p, drone, checkpointer=sqlite_checkpointer(db))
    try:
        from drone_agent.perception.detector import YOLODetector
        detector = YOLODetector()
    except Exception as e:
        detector = None
        print(f"YOLO unavailable: {e}")
    captions, frames, incidents = [], [], []
    t0 = time.perf_counter()
    for f in vlm_frames(cfg, samples, datetime(2026, 11, 25, 23, 40), VLMCaptioner(), zone_cycle=["main_gate"],
                        detector=detector, on_caption=lambda fr, d: captions.append(d)):
        r = p.process(f)
        drone.sync_from_telemetry(f.telemetry)
        frames.append(r)
        for a in r.alerts:
            if should_open_incident(a) and not incidents:  # the first serious alert goes to the team
                incidents.append((a, responder.handle(a, r)))
    p.index.commit()
    perception_s = time.perf_counter() - t0
    tel = [r.frame.telemetry for r in frames]
    zones = sorted({t.zone for t in tel})
    st.check(1, "telemetry", len(tel) == len(samples) and all(t.battery_pct > 0 and t.altitude_m > 0 and t.lat and t.lon
                                                              for t in tel),
             f"{len(tel)} simulated telemetry records (GPS, altitude, battery, zone) attached; zones {zones} "
             "(video mode takes the zone from the caption when it names one)", dt=0.0)
    ok_caps = [c for c in captions if "error" not in c]
    boxes = sum(len((r.frame.visual or {}).get("objects", [])) for r in frames)
    st.check(3, "perception", len(ok_caps) == len(samples) and detector is not None,
             f"{len(ok_caps)}/{len(samples)} VLM captions, {boxes} YOLO boxes; {perception_s / len(samples):.1f} s/frame "
             f"(VLM + YOLO + pipeline + incident team)", dt=perception_s)
    people = {d.entity_id for r in frames for d in r.detections if d.object_type == "person"}
    st.check(4, "tracking", bool(people), f"person track ids: {sorted(people)}", dt=0.0)
    stats = p.index.stats()
    hits = p.index.semantic_search("a person walking at night", 3)
    st.check(5, "indexing", stats["frames"] == len(samples) and hits,
             f"{stats['frames']} frames, {stats['detections']} detections indexed; semantic top hit frame "
             f"{hits[0]['frame_id'] if hits else '-'}")
    alerts = [a for r in frames for a in r.alerts]
    st.check(6, "alert", any(a.rule_id in {"NIGHT_PERSON", "LOITERING", "INTRUSION", "RESTRICTED_ZONE"} for a in alerts),
             "; ".join(f"{a.rule_id}({a.severity.value})" for a in alerts) or "none")
    if not incidents:
        st.check(7, "agents", False, "no HIGH/CRITICAL alert reached the incident team")
        return write(st, started, args)
    alert, state = incidents[0]
    senders = [m["from"] for m in state["messages"]]
    parallel = any("in parallel" in m["content"] for m in state["messages"])
    st.check(7, "agents", parallel and {"perception", "tracking", "telemetry", "security_analyst", "safety",
                                        "response"} <= set(senders) and state.get("plan_check", {}).get("ok"),
             f"incident {state['incident_id']}: parallel gather={parallel}, threat {state['assessment']['threat_level']}, "
             f"plan check ok={state.get('plan_check', {}).get('ok')}")

    # 8 human: paused, then a simulated restart (new responder on the same SQLite checkpoint), then approval
    pending = responder.pending(state)
    flights_before = sum(e["command"] in FLIGHT_COMMANDS for e in drone.audit)
    restarted = IncidentResponder(p, drone, checkpointer=sqlite_checkpointer(db))
    out = restarted.resume(state["incident_id"], approved=True, by="acceptance-operator")
    st.check(8, "human", pending is not None and flights_before == 0 and out.get("approval", {}).get("approved"),
             f"paused before any flight ({flights_before} flight commands); resumed after a simulated restart and "
             f"approved by {out.get('approval', {}).get('by')}")

    # 9 safety + action
    flew = [e["command"] for e in drone.audit if e["command"] in FLIGHT_COMMANDS and e.get("ok")]
    st.check(9, "safety+action", out.get("preflight", {}).get("ok") and out.get("outcome") == "executed" and flew,
             f"pre-flight ok={out.get('preflight', {}).get('ok')}; outcome {out.get('outcome')}; drone API: {', '.join(flew)}")

    # 10 memory
    rec = p.index.incidents(alert.alert_id)
    st.check(10, "memory", rec and rec[0]["status"] == "executed",
             f"incident record in the index: {rec[0]['status'] if rec else 'missing'}")

    # 11 Q&A with the live LLM, from memory
    llm = get_llm()
    agent = SecurityAnalystAgent(p, llm, drone=drone)
    a1 = agent.ask(f"Why was the alert at {alert.timestamp:%H:%M} raised?")
    a2 = SecurityAnalystAgent(p, llm, drone=drone).ask("Did the drone respond to the person at the main gate?")
    ok11 = llm is not None and a1.mode == "llm" and any("explain_alert" in c for c in a1.tool_calls) and \
        any(w in a1.text.lower() for w in ("night", "person")) and \
        any(w in a2.text.lower() for w in ("executed", "dispatched", "flew", "fly_to", "responded", "yes"))
    st.check(11, "Q&A", ok11, f"tools {a1.tool_calls + a2.tool_calls}")
    st.answers = [(f"Why was the alert at {alert.timestamp:%H:%M} raised?", a1.text),
                  ("Did the drone respond to the person at the main gate?", a2.text)]
    write(st, started, args)


def write(st, started, args):
    rows = sorted(st.rows)
    passed = sum(ok for _, _, ok, _, _ in rows)
    lines = ["# End-to-end acceptance test", "",
             f"Run {started:%Y-%m-%d %H:%M} by `python scripts/acceptance_e2e.py` on `{Path(args.clip).name}` "
             f"(live models: {settings.vlm_model}, {settings.llm_model}, YOLOv8n; RTX 3050 6 GB). One uninterrupted "
             "process, from video to a question about what was done.", "",
             f"**Result: {passed}/{len(rows)} stages passed.**", "",
             "Stages 1-7 run inside one frame-by-frame loop; their total is shown on stage 3 (perception).", "",
             "| # | Stage | Result | Evidence | Time |", "|---|---|---|---|---|"]
    lines += [f"| {n} | {name} | {'PASS' if ok else '**FAIL**'} | {detail} | {dt:.1f} s |" for n, name, ok, detail, dt in rows]
    for q, a in getattr(st, "answers", []):
        lines += ["", f"**Q: {q}**", "", "> " + a.replace("\n", "\n> ")]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {passed}/{len(rows)}")


if __name__ == "__main__":
    main()
