"""Command line interface.

    python -m drone_agent generate                      # write data/scenarios/day_01.json
    python -m drone_agent run [--scenario F] [--speed S] [--llm-review]
    python -m drone_agent query truck | --object person --from 00:00 --to 05:00
    python -m drone_agent search "someone acting suspicious near the fence"
    python -m drone_agent alerts [--min high]
    python -m drone_agent summary
    python -m drone_agent ask ["What objects were in the video?"]   # no arg = chat
    python -m drone_agent video --path clip.mp4 [--every 2] | --images folder/
    python -m drone_agent bench --frames 20000
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

from .config import ROOT, RUNTIME_DIR, PropertyConfig, settings

SCENARIO = ROOT / "data" / "scenarios" / "day_01.json"
SEV_COLOR = {"critical": "\033[1;41m", "high": "\033[1;31m", "medium": "\033[33m", "low": "\033[36m",
             "info": "\033[37m"}
RESET = "\033[0m"


def _out(s: str = "") -> None:
    try:
        print(s, flush=True)
    except UnicodeEncodeError:
        print(s.encode("ascii", "replace").decode(), flush=True)


def _index(fresh: bool = False, vector: bool | None = None):
    from .index import FrameIndex, VectorIndex

    vec = None
    if settings.use_vector_index if vector is None else vector:
        try:
            vec = VectorIndex(settings.vector_dir)
        except Exception as e:  # chroma/embedding model unavailable
            _out(f"[warn] vector index disabled: {e}")
    idx = FrameIndex(settings.db_path, vector=vec)
    if fresh:
        idx.reset()
    return idx


def _rebuild_pipeline(idx):
    """Re-hydrate tracker/context from the stored frames so query/ask work in a new process."""
    from .index import FrameIndex
    from .models import Frame, Telemetry
    from .pipeline import SecurityPipeline

    cfg = PropertyConfig.load()
    rows = idx.frames_between(limit=10**7)
    p = SecurityPipeline(cfg, index=FrameIndex())  # in-memory replay of the stored day
    for r in rows:
        tel = Telemetry(datetime.fromisoformat(r["ts"]), r["lat"], r["lon"], r["altitude_m"], r["battery_pct"],
                        0.0, r["zone"], r["drone_status"])
        p.process(Frame(r["frame_id"], tel.timestamp, r["description"], tel, r["image_path"], r["source"]),
                  commit=False)
    p.index.commit()
    p.context.finalize()
    p.index.vector = idx.vector  # reuse persisted semantic index
    return p


def _print_result(r, verbose: bool = False) -> None:
    ts = f"{r.frame.timestamp:%H:%M}"
    tel = r.frame.telemetry
    if verbose or r.detections or r.alerts:
        _out(f"\033[90m[{ts}] #{r.frame.frame_id:<4} {tel.zone:<15} alt {tel.altitude_m:>5.0f}m "
             f"bat {tel.battery_pct:>5.1f}%  {r.frame.description}{RESET}")
    for d, line in zip(r.detections, r.logs):
        tag = ""
        if "verified" in d.attributes:
            tag = "  [detector: " + ("confirmed" if d.attributes["verified"] else "not seen") +                   (", detector-only" if d.attributes.get("source") == "detector" else "") + "]"
        _out(f"   LOG    {line}{tag}")
    for a in r.alerts:
        _out(f"   {SEV_COLOR[a.severity.value]}ALERT  [{a.severity.value.upper()}] {a.message}{RESET}")
        _out(f"          -> {a.analyst_note or a.recommendation}")
    for an in r.anomalies:
        _out(f"   \033[35mUNUSUAL{RESET} {an['summary']}")


def _baseline(cfg):
    """Learned-normality baseline (USE_BASELINE=1, default): 14 simulated routine days before the test day."""
    if not settings.use_baseline:
        return None
    from .baseline import default_baseline
    return default_baseline(cfg, settings.baseline_days)


def cmd_generate(args):
    from .simulator import build_day_scenario, save_frames

    frames = build_day_scenario(PropertyConfig.load())
    save_frames(frames, args.out)
    _out(f"Wrote {len(frames)} frames to {args.out}")


def cmd_run(args):
    from .agent import SecurityAnalystAgent
    from .llm import get_llm
    from .pipeline import SecurityPipeline
    from .simulator import build_day_scenario, load_frames
    from .summarizer import llm_summary, one_sentence_summary

    cfg = PropertyConfig.load()
    frames = load_frames(args.scenario) if Path(args.scenario).exists() else build_day_scenario(cfg)
    idx = _index(fresh=True)
    llm = get_llm() if (args.llm_review or args.llm_segments) else None
    agent_holder = {}
    p = SecurityPipeline(
        cfg, index=idx, on_result=lambda r: _print_result(r, args.verbose),
        alert_reviewer=(lambda a, ctx: agent_holder["a"].review_alert(a, ctx)) if llm and args.llm_review else None,
        segment_summarizer=(lambda s: agent_holder["a"].summarize_segment(s)) if llm and args.llm_segments else None,
        baseline=_baseline(cfg),
    )
    agent_holder["a"] = SecurityAnalystAgent(p, llm)
    _out(f"== Drone Security Analyst :: {cfg.property_name} :: {len(frames)} frames "
         f"(LLM review: {'on' if p.alert_reviewer else 'off'}) ==")
    p.run(frames, realtime_delay=args.speed)
    st = idx.stats()
    _out(f"\nProcessed {st['frames']} frames, {st['detections']} detections, {st['alerts']} alerts "
         f"in {p.metrics['seconds']:.2f}s pipeline time. Index: {settings.db_path}")
    summary = one_sentence_summary(idx, p.tracker)
    if llm:
        try:
            summary = llm_summary(llm, idx, p.tracker)
        except Exception:
            pass
    _out(f"\nVIDEO SUMMARY: {summary}")
    if p.baseline is not None:
        from .agent import unusual_activity_text
        _out("\nUNUSUAL ACTIVITY (learned normality; context, not alerts)\n" + unusual_activity_text(p))


def cmd_query(args):
    idx = _index(vector=False)
    rows = idx.query_detections(args.term, args.object, args.zone, args.color, args.action, args.start, args.end)
    _out(f"{len(rows)} result(s)")
    for r in rows:
        _out(f"  #{r['frame_id']:<4} {r['entity_id'] or '':<5} {r['log_line']}")


def cmd_search(args):
    idx = _index()
    for r in idx.semantic_search(args.text, args.k):
        _out(f"  {r.get('score', '')!s:>6}  {r['ts'][11:16]}  {r.get('description') or r.get('text')}")


def cmd_alerts(args):
    idx = _index(vector=False)
    for a in idx.alerts(args.min):
        _out(f"  {a['ts'][11:16]} {SEV_COLOR[a['severity']]}[{a['severity'].upper():8}]{RESET} {a['message']}")
        _out(f"        -> {a['analyst_note'] or a['recommendation']}")


def cmd_summary(args):
    from .llm import get_llm
    from .summarizer import llm_summary, one_sentence_summary

    p = _rebuild_pipeline(_index(vector=False))
    _out(one_sentence_summary(p.index, p.tracker))
    llm = get_llm()
    if llm and not args.no_llm:
        _out("\nLLM summary: " + llm_summary(llm, p.index, p.tracker))


def cmd_ask(args):
    from .agent import SecurityAnalystAgent
    from .llm import get_llm

    p = _rebuild_pipeline(_index())
    llm = None if args.no_llm else get_llm()
    agent = SecurityAnalystAgent(p, llm)
    _out(f"[agent mode: {'LLM ' + settings.llm_model if llm else 'offline fallback'}]")

    def one(q):
        t0 = time.time()
        ans = agent.ask(q)
        if ans.tool_calls:
            _out("\033[90m  tools: " + ", ".join(ans.tool_calls) + RESET)
        _out(f"\033[1mAgent:\033[0m {ans.text}  \033[90m({time.time() - t0:.1f}s){RESET}")

    if args.question:
        one(" ".join(args.question))
        return
    _out("Ask about the patrol (empty line to quit).")
    while True:
        try:
            q = input("\nYou: ").strip()
        except EOFError:
            break
        if not q:
            break
        one(q)


def cmd_video(args):
    from .perception import VLMCaptioner
    from .pipeline import SecurityPipeline
    from .summarizer import one_sentence_summary
    from .video_source import extract_video_frames, list_images, vlm_frames

    cfg = PropertyConfig.load()
    out_dir = RUNTIME_DIR / "video_frames"
    samples = (list_images(args.images) if args.images
               else extract_video_frames(args.path, out_dir, args.every, args.max_frames))
    _out(f"Captioning {len(samples)} frames with VLM {settings.vlm_model} ...")
    idx = _index(fresh=True)
    p = SecurityPipeline(cfg, index=idx, on_result=lambda r: _print_result(r, True))
    start = datetime.fromisoformat(args.start) if args.start else datetime.now().replace(microsecond=0)
    zones = [args.zone] if args.zone else None
    detector = None
    if not args.no_detector:
        try:
            from .perception.detector import YOLODetector
            detector = YOLODetector()
            _out("Object detector: YOLOv8n (second opinion + appearance re-ID)")
        except Exception as e:
            _out(f"[warn] object detector unavailable ({type(e).__name__}); VLM only")
    t0 = time.perf_counter()
    p.run(vlm_frames(cfg, samples, start, VLMCaptioner(), args.telemetry, zone_cycle=zones, detector=detector))
    _out(f"\nVLM + pipeline: {len(samples)} frames in {time.perf_counter() - t0:.1f}s "
         f"({(time.perf_counter() - t0) / max(1, len(samples)):.1f}s/frame)")
    _out("\nVIDEO SUMMARY: " + one_sentence_summary(idx, p.tracker))


def cmd_incidents(args):
    """Run the day with the multi-agent incident team handling every HIGH/CRITICAL alert."""
    from .drone_api import DroneControlAPI
    from .llm import get_llm
    from .multi_agent import IncidentResponder, should_open_incident
    from .pipeline import SecurityPipeline
    from .simulator import build_day_scenario, load_frames

    cfg = PropertyConfig.load()
    frames = load_frames(args.scenario) if Path(args.scenario).exists() else build_day_scenario(cfg)
    p = SecurityPipeline(cfg)
    drone = DroneControlAPI(cfg, fail_next=args.fail_next)
    approver = None
    if args.approve == "auto":
        approver = lambda s: {"approved": True, "by": "auto-policy"}  # noqa: E731
    elif args.approve == "reject":
        approver = lambda s: {"approved": False, "by": "auto-policy"}  # noqa: E731
    resp = IncidentResponder(p, drone, llm=get_llm() if args.llm else None, approver=approver)
    colors = {"perception": "36", "tracking": "35", "telemetry": "96", "security_analyst": "31", "safety": "33",
              "response": "32", "human": "1;37", "executor": "34", "supervisor": "90"}
    for f in frames:
        r = p.process(f)
        drone.sync_from_telemetry(f.telemetry)
        if args.battery is not None:
            drone.state.battery_pct = args.battery
        for a in r.alerts:
            if not should_open_incident(a):
                continue
            _out(f"\n{SEV_COLOR[a.severity.value]} INCIDENT {RESET} {a.timestamp:%H:%M} {a.message}")
            st = resp.handle(a, r)
            pend = resp.pending(st)
            if pend:  # graph paused at the human-approval interrupt
                for m in st["messages"]:
                    if m["from"] != "supervisor":
                        _out(f"  \033[{colors[m['from']]}m{m['from']:>16}\033[0m -> {m['to']}: {m['content']}")
                ans = input(f"  >>> Approve drone actions {pend['actions']}? [y/N] ").strip().lower()
                before = len(st["messages"])
                st = resp.resume(st["incident_id"], approved=ans.startswith("y"), by="terminal-operator")
                msgs = st["messages"][before:]
            else:
                msgs = st["messages"]
            for m in msgs:
                if m["from"] != "supervisor" or args.verbose:
                    _out(f"  \033[{colors[m['from']]}m{m['from']:>16}\033[0m -> {m['to']}: {m['content']}")
            _out(f"  OUTCOME: {st.get('outcome')}")
            drone.execute("return_to_dock", requested_by="post-incident")
    _out(f"\nDrone API audit log: {len(drone.audit)} calls "
         f"({sum(1 for e in drone.audit if not e['ok'])} failed).")


def cmd_explain(args):
    """Why did an alert fire? Rule inputs, evidence frame, entity history (and incident outcome if recorded)."""
    from .agent import resolve_alert
    from .explain import explain_alert

    p = _rebuild_pipeline(_index(vector=False))
    aid = resolve_alert(p.index, " ".join(args.alert))
    if aid is None:
        _out("No matching alert. Alerts: " + ", ".join(f"{a['alert_id']} {a['ts'][11:16]} {a['rule_id']}"
                                                       for a in p.index.alerts()))
        return
    _out(explain_alert(aid, p.index, p.tracker, p.cfg))


def cmd_report(args):
    """Daily security report (Markdown): summary, incidents, vehicles, people, suspicious activity."""
    from .summarizer import REPORT_SECTIONS, security_report

    p = _rebuild_pipeline(_index(vector=False))
    text = security_report(p.index, p.tracker, p.cfg, args.section or REPORT_SECTIONS)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        _out(f"wrote {args.out}")
    else:
        _out(text)


def cmd_prune(args):
    """Retention: delete stored frames, detections, alerts and vectors older than N days."""
    idx = _index()
    counts = idx.prune(args.days)
    _out(f"pruned data older than {args.days} days: {counts}")


def cmd_bench(args):
    from .index import FrameIndex, HashEmbedder, VectorIndex
    from .pipeline import SecurityPipeline
    from .simulator import random_frames

    cfg = PropertyConfig.load()
    vec = VectorIndex(None, embedder=HashEmbedder()) if args.vector else None
    db = RUNTIME_DIR / "bench.db"
    if db.exists():
        db.unlink()
    p = SecurityPipeline(cfg, index=FrameIndex(db, vector=vec))
    t0 = time.perf_counter()
    for i, f in enumerate(random_frames(cfg, args.frames), 1):
        p.process(f, commit=False)
        if i % 1000 == 0:
            p.index.commit()
    p.index.commit()
    dt = time.perf_counter() - t0
    st = p.index.stats()
    _out(f"Ingested {st['frames']} frames / {st['detections']} detections / {st['alerts']} alerts in {dt:.2f}s "
         f"-> {st['frames'] / dt:,.0f} frames/s (vector index: {'on' if vec else 'off'})")
    for name, fn in [("query 'truck'", lambda: p.index.query_detections("truck")),
                     ("query person 00:00-05:00", lambda: p.index.query_detections(object_type="person",
                                                                                   start="00:00", end="05:00")),
                     ("full-text 'climbing fence'", lambda: p.index.text_search("climbing fence")),
                     ("alerts >= high", lambda: p.index.alerts("high"))]:
        t1 = time.perf_counter()
        n = len(fn())
        _out(f"  {name:<28} {n:>6} rows  {(time.perf_counter() - t1) * 1000:7.2f} ms")
    if vec:
        t1 = time.perf_counter()
        p.index.semantic_search("someone climbing the fence at night", 5)
        _out(f"  {'semantic search (top-5)':<28} {5:>6} rows  {(time.perf_counter() - t1) * 1000:7.2f} ms")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="drone_agent", description="Drone Security Analyst Agent")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write the simulated day scenario to JSON")
    g.add_argument("--out", default=str(SCENARIO))
    g.set_defaults(fn=cmd_generate)

    r = sub.add_parser("run", help="process the simulated feed (telemetry + frames)")
    r.add_argument("--scenario", default=str(SCENARIO))
    r.add_argument("--speed", type=float, default=0.0, help="seconds to sleep per frame (demo 'live' feel)")
    r.add_argument("--llm-review", action="store_true", help="LLM analyst note on HIGH/CRITICAL alerts")
    r.add_argument("--llm-segments", action="store_true", help="LLM-written hourly segment summaries")
    r.add_argument("-v", "--verbose", action="store_true", help="also print empty patrol frames")
    r.set_defaults(fn=cmd_run)

    q = sub.add_parser("query", help="structured index query")
    q.add_argument("term", nargs="?")
    q.add_argument("--object")
    q.add_argument("--zone")
    q.add_argument("--color")
    q.add_argument("--action")
    q.add_argument("--from", dest="start")
    q.add_argument("--to", dest="end")
    q.set_defaults(fn=cmd_query)

    s = sub.add_parser("search", help="semantic frame search")
    s.add_argument("text")
    s.add_argument("-k", type=int, default=5)
    s.set_defaults(fn=cmd_search)

    a = sub.add_parser("alerts", help="list alerts")
    a.add_argument("--min", help="minimum severity")
    a.set_defaults(fn=cmd_alerts)

    su = sub.add_parser("summary", help="one-sentence video summary")
    su.add_argument("--no-llm", action="store_true")
    su.set_defaults(fn=cmd_summary)

    ex = sub.add_parser("explain", help="why an alert fired (id like ALR-0002, or e.g. '02:30 intrusion')")
    ex.add_argument("alert", nargs="+")
    ex.set_defaults(fn=cmd_explain)

    rp = sub.add_parser("report", help="daily security report (summary, incidents, vehicles, people, suspicious)")
    rp.add_argument("--section", action="append", choices=["daily", "incidents", "vehicles", "people", "suspicious"])
    rp.add_argument("--out", help="write Markdown to this file")
    rp.set_defaults(fn=cmd_report)

    pr = sub.add_parser("prune", help="retention: delete stored data older than N days")
    pr.add_argument("--days", type=float, required=True)
    pr.set_defaults(fn=cmd_prune)

    k = sub.add_parser("ask", help="ask the agent (chat if no question)")
    k.add_argument("question", nargs="*")
    k.add_argument("--no-llm", action="store_true")
    k.set_defaults(fn=cmd_ask)

    v = sub.add_parser("video", help="real footage via VLM")
    v.add_argument("--path")
    v.add_argument("--images")
    v.add_argument("--every", type=float, default=2.0)
    v.add_argument("--max-frames", type=int, default=60)
    v.add_argument("--telemetry", help="optional telemetry CSV")
    v.add_argument("--start", help="ISO start time of footage")
    v.add_argument("--zone", help="property zone the camera is watching (no telemetry in real clips)")
    v.add_argument("--no-detector", action="store_true", help="skip the YOLO second opinion")
    v.set_defaults(fn=cmd_video)

    inc = sub.add_parser("incidents", help="multi-agent incident response over the simulated day")
    inc.add_argument("--scenario", default=str(SCENARIO))
    inc.add_argument("--approve", choices=["ask", "auto", "reject"], default="ask",
                     help="ask = pause for a human y/n (LangGraph interrupt)")
    inc.add_argument("--battery", type=float, help="force drone battery %% (e.g. 24 to see the safety veto)")
    inc.add_argument("--fail-next", type=int, default=0, help="inject N drone link failures")
    inc.add_argument("--llm", action="store_true", help="LLM narrative in the security analyst")
    inc.add_argument("-v", "--verbose", action="store_true", help="show supervisor routing messages")
    inc.set_defaults(fn=cmd_incidents)

    b = sub.add_parser("bench", help="scalability benchmark")
    b.add_argument("--frames", type=int, default=20000)
    b.add_argument("--vector", action="store_true")
    b.set_defaults(fn=cmd_bench)

    args = ap.parse_args(argv)
    if sys.platform == "win32":
        import os
        os.system("")  # enable ANSI colours in Windows terminals
    args.fn(args)


if __name__ == "__main__":
    main()
