"""HTTP + WebSocket service for the Drone Security Analyst Agent (FastAPI).

    uvicorn drone_agent.api:app --port 8000          # API docs: http://localhost:8000/docs
                                                     # React console: http://localhost:8000/app/ (after
                                                     # `npm run build` in frontend/)

Endpoints
    GET  /health                 liveness + dependency status (LLM / VLM / vector index) -> "ok" | "degraded"
    GET  /ready                  readiness (pipeline loaded)
    POST /frames                 ingest one frame (caption + telemetry) -> logs, alerts, incidents opened
    POST /scenario/run           replay the rest of the simulated day
    POST /scenario/step          replay the next n frames            GET /scenario  replay progress
    POST /scenario/reset         fresh pipeline, drone and incident records
    GET  /overview               operations overview: KPIs, status, alerts per hour, recent serious alerts
    GET  /alerts                 ?min_severity=high&start=00:00&end=05:00   (each alert carries its evidence)
    GET  /alerts/{id}/explain    why the alert fired: rule inputs, evidence frame, history, incident outcome
    GET  /entities               tracked objects (entity memory)     GET /entities/{id}  one entity + its alerts
    GET  /telemetry              telemetry per frame (time, position, altitude, battery, zone, status)
    GET  /query                  ?term=truck&object_type=&zone=&start=&end=
    GET  /search                 ?q=someone climbing the fence    (semantic)
    POST /ask                    {"question": "..."} -> agent answer + tool calls + retrieved evidence
    GET  /summary                one-sentence video summary
    GET  /report                 daily security report (Markdown): summary, incidents, vehicles, people, suspicious
    GET  /incidents              incidents (multi-agent workflow)     GET /incidents/{id}  full agent trace
    POST /incidents/{id}/decision  {"approved": true, "by": "guard-1"} -> resumes the LangGraph interrupt
    GET  /drone                  simulated drone status + API audit log
    POST /drone/inject           demo failure injection: battery level, link down, N command failures
    POST /admin/prune            retention: delete data older than N days (default RETENTION_DAYS)
    GET  /footage                real clips (cached VLM captions + YOLO boxes) replayed through the pipeline
    GET  /footage/{clip}         per frame: image, boxes, parsed detections with tracking ids, alerts
    GET  /videos/sources         clips that can be processed (data/samples/videos + uploads)
    POST /videos                 process a clip: YOLO + VLM + the full pipeline, frame by frame ("video" events on /ws)
    POST /videos/upload          upload an .mp4 to process (needs python-multipart)
    GET  /videos                 jobs   GET /videos/{id}  frames with boxes, ids, captions, alerts, timings
    GET  /videos/{id}/frames/{n}.jpg   GET /videos/{id}/annotated.mp4  (boxes + HUD burned in)
    GET  /videos/{id}/source.mp4 the original clip for playback   GET /videos/locate/{incident} clip + moment
    GET  /events                 the most recent events (the same ones /ws streams), to seed a client
    GET  /site                   property layout: zones (position, restriction, adjacency), geofence, dock
    WS   /ws                     live event stream: frame, alert, incident, drone, reset

Design: one pipeline per process (one property). In production this is one stateless API in front of
per-property workers that own the entity memory (see docs/ARCHITECTURE.md §5). Model failures never
fail a request: the agent falls back to the deterministic router, and /health reports "degraded".
Every event the console shows comes from this process (no client-side simulation).
"""
from __future__ import annotations

import asyncio
import hmac
import json
import re
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from threading import Lock, Thread
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .agent import SecurityAnalystAgent
from .config import ROOT, PropertyConfig, settings
from .drone_api import DroneControlAPI
from .explain import explain_alert
from .incident_store import IncidentStore
from .index import FrameIndex
from .llm import get_llm, ollama_models
from .logging_utils import event, get_logger
from .models import Frame, Severity, Telemetry
from .multi_agent import IncidentResponder, incident_record, should_open_incident, sqlite_checkpointer
from .pipeline import SecurityPipeline
from .simulator import build_day_scenario
from .summarizer import REPORT_SECTIONS, one_sentence_summary, security_report

log = get_logger("drone_agent.api")
app = FastAPI(title="Drone Security Analyst Agent", version="0.3.0")
FRONTEND_DIST = ROOT / "frontend" / "dist"
EVAL_DIR = ROOT / "data" / "eval"


# ---------------------------------------------------------------- request models
class TelemetryIn(BaseModel):
    lat: float
    lon: float
    altitude_m: float = 50
    battery_pct: float = 100
    heading_deg: float = 0
    zone: str = "main_gate"
    status: str = "patrol"


class FrameIn(BaseModel):
    timestamp: datetime
    description: str = Field(..., description="caption (simulated text or VLM output)")
    telemetry: TelemetryIn
    source: str = "simulated"


class AskIn(BaseModel):
    question: str


class DecisionIn(BaseModel):
    approved: bool
    by: str = "operator"
    note: str = ""


class StepIn(BaseModel):
    n: int = Field(20, ge=1, le=10000)


class InjectIn(BaseModel):
    battery_pct: float | None = Field(None, ge=0, le=100)
    link_ok: bool | None = None
    fail_next: int | None = Field(None, ge=0, le=10)


# ---------------------------------------------------------------- response models (the API contract;
# frontend/src/api/schema.d.ts is generated from these via OpenAPI)
class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class AlertOut(_Open):
    alert_id: str
    rule_id: str
    severity: str
    severity_rank: int
    message: str
    ts: str
    frame_id: int
    zone: str
    entity_id: str | None = None
    recommendation: str = ""
    analyst_note: str | None = ""
    evidence: dict[str, Any] = {}


class AgentMessage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    sender: str = Field(alias="from")
    to: str
    content: str
    ts: str | None = None


class IncidentOut(_Open):
    incident_id: str
    alert_id: str | None = None
    rule_id: str | None = None
    alert: str | None = None
    ts: str | None = None
    zone: str | None = None
    entity_id: str | None = None
    threat: str | None = None
    status: str
    proposed_actions: list[str] = []
    approval: dict[str, Any] | None = None
    safety: dict[str, Any] = {}
    trace: list[str] = []
    messages: list[AgentMessage] = []
    execution: list[dict[str, Any]] = []


class DroneStatusOut(_Open):
    drone_id: str
    zone: str
    battery_pct: float
    altitude_m: float
    status: str
    link_ok: bool
    spotlight: bool
    recording: bool
    flight_ready: bool
    est_flight_minutes: int


class DroneOut(BaseModel):
    status: DroneStatusOut
    audit: list[dict[str, Any]]
    fail_next: int


class ScenarioOut(BaseModel):
    pos: int
    total: int
    frames: int
    alerts: int
    incidents: list[dict[str, Any]] = []


class EntityOut(BaseModel):
    entity_id: str
    object_type: str
    label: str
    first_seen: str
    last_seen: str
    zone: str
    sightings: int
    entries: list[str]
    known: bool | None = None
    clothing: str | None = None
    role: str | None = None
    zone_minutes: dict[str, float]
    history: list[dict[str, Any]]
    alert_ids: list[str]
    possible_match: dict[str, Any] | None = None


class TelemetryPoint(BaseModel):
    frame_id: int
    ts: str
    lat: float
    lon: float
    altitude_m: float
    battery_pct: float
    zone: str
    status: str | None = None


class OverviewOut(BaseModel):
    property_name: str
    drones: int
    status: str  # all_clear | attention | action_needed | idle
    frames: int
    total_frames: int
    detections: int
    tracked_objects: dict[str, int]
    alerts_by_severity: dict[str, int]
    incidents_by_status: dict[str, int]
    awaiting_approval: int
    safety_vetoes: int
    drone: DroneStatusOut
    alerts_per_hour: list[dict[str, Any]]
    recent_serious: list[AlertOut]
    summary: str


class AskOut(BaseModel):
    answer: str
    mode: str
    tool_calls: list[str]
    evidence: list[dict[str, Any]] = []


class FootageFrame(BaseModel):
    index: int
    name: str
    image_url: str
    width: int | None = None
    height: int | None = None
    ts: str
    caption: str
    vlm_latency_s: float | None = None
    boxes: list[dict[str, Any]]
    detections: list[dict[str, Any]]
    alerts: list[dict[str, Any]]
    truth: dict[str, Any] = {}


class SiteZone(BaseModel):
    key: str
    name: str
    lat: float
    lon: float
    restricted: str
    adjacent: list[str]
    alerts: int
    serious_alerts: int


class SiteOut(BaseModel):
    property_name: str
    center: dict[str, float]
    geofence_radius_m: float
    max_altitude_m: float
    night_hours: str
    zones: list[SiteZone]
    drone_zone: str
    drone_status: str


class EventOut(BaseModel):
    seq: int
    type: str
    data: dict[str, Any]


class FootageClip(BaseModel):
    clip: str
    frames: int
    night: bool
    zone: str


# ---------------------------------------------------------------- state
class State:
    def __init__(self, use_llm: bool | None = None, incident_db: str | Path | None = None):
        self.lock = Lock()  # pipeline + tracker are stateful: serialise writes
        self.cfg = PropertyConfig.load()
        self.use_llm = use_llm
        self.vector = None
        if settings.use_vector_index:
            try:
                from .index import VectorIndex
                self.vector = VectorIndex(None, collection=f"api_{uuid.uuid4().hex[:6]}")
            except Exception as e:  # chromadb / embedding model missing -> FTS fallback
                event(log, "vector index unavailable", error=str(e))
        self.baseline = None
        if settings.use_baseline:  # learned normality from simulated history days (cheap: parsing only)
            from .baseline import default_baseline
            self.baseline = default_baseline(self.cfg, settings.baseline_days)
        self.pipeline = SecurityPipeline(self.cfg, index=FrameIndex(vector=self.vector), baseline=self.baseline)
        self.drone = DroneControlAPI(self.cfg)
        self.llm = get_llm() if (settings.use_llm if use_llm is None else use_llm) else None
        self.agent = SecurityAnalystAgent(self.pipeline, self.llm, drone=self.drone)
        # Durable approvals: paused workflows (checkpointer) and their records (store) share one SQLite
        # file, so incidents awaiting a human survive a restart. Falls back to in-memory if the optional
        # checkpointer package is missing or DURABLE_INCIDENTS=0.
        self.incident_db = incident_db or (settings.incident_db if settings.durable_incidents else None)
        saver = sqlite_checkpointer(self.incident_db) if self.incident_db else None
        self.store = IncidentStore(self.incident_db) if saver is not None else None
        self.durable = saver is not None
        if self.incident_db and saver is None:
            event(log, "durable incidents unavailable", reason="langgraph-checkpoint-sqlite not installed")
        self.incidents = IncidentResponder(self.pipeline, self.drone, checkpointer=saver)  # human interrupt
        self.incident_log: dict[str, dict[str, Any]] = self.store.load_all() if self.store else {}
        if self.incident_log:
            event(log, "incidents restored", total=len(self.incident_log),
                  awaiting=sum(r["status"] == "awaiting_approval" for r in self.incident_log.values()))
        self.next_id = 1
        self.scenario = build_day_scenario(self.cfg)
        self.pos = 0
        self.events: deque[dict[str, Any]] = deque(maxlen=5000)
        self.seq = 0
        self._ev_lock = Lock()
        self._footage: dict[str, list[dict]] = {}
        if settings.retention_days:  # retention applied at start-up for a persistent index
            self.pipeline.index.prune(settings.retention_days)

    # events for the WebSocket stream (thread-safe; read by polling seq numbers)
    def emit(self, kind: str, data: Any) -> None:
        with self._ev_lock:
            self.seq += 1
            self.events.append({"seq": self.seq, "type": kind, "data": data})

    def events_after(self, seq: int) -> list[dict[str, Any]]:
        with self._ev_lock:
            return [e for e in self.events if e["seq"] > seq]

    def ingest(self, frame: Frame) -> dict[str, Any]:
        with self.lock:
            r = self.pipeline.process(frame)
            self.drone.sync_from_telemetry(frame.telemetry)
            opened = []
            tel = frame.telemetry
            self.emit("frame", {"frame_id": frame.frame_id, "ts": frame.timestamp.isoformat(), "zone": tel.zone,
                                "altitude_m": tel.altitude_m, "battery_pct": tel.battery_pct, "status": tel.status,
                                "lat": tel.lat, "lon": tel.lon, "description": frame.description, "logs": r.logs})
            for a in r.alerts:
                event(log, "alert", alert_id=a.alert_id, rule=a.rule_id, severity=a.severity.value,
                      zone=a.zone, entity=a.entity_id, message=a.message)
                self.emit("alert", {**a.to_dict(), "severity_rank": a.severity.rank})
                if should_open_incident(a):
                    st = self.incidents.handle(a, r)
                    rec = self._record(st)
                    opened.append(rec)
                    event(log, "incident", incident_id=rec["incident_id"], status=rec["status"],
                          threat=rec.get("threat"), trace=[m["from"] for m in st["messages"]])
            for an in r.anomalies:
                rec = {k: v for k, v in an.items() if not k.startswith("_")}
                event(log, "anomaly", anomaly_id=rec["anomaly_id"], label=rec["label"], zone=rec["zone"],
                      summary=rec["summary"])
                self.emit("anomaly", rec)
            self.next_id = max(self.next_id, frame.frame_id + 1)
            dets = [{"object_type": d.object_type, "label": d.display_label, "action": d.action, "count": d.count,
                     "entity_id": d.entity_id, "confidence": d.confidence, "verified": d.attributes.get("verified"),
                     "source": d.attributes.get("source", "vlm")} for d in r.detections]
            return {"frame_id": frame.frame_id, "logs": r.logs, "alerts": [a.to_dict() for a in r.alerts],
                    "incidents": opened, "detections": dets}

    def _record(self, st: dict) -> dict[str, Any]:
        rec = incident_record(st, self.incidents.pending(st))
        self.incident_log[rec["incident_id"]] = rec
        if self.store:
            self.store.save(rec)
        self.emit("incident", rec)
        return rec

    def replay(self, n: int) -> dict[str, Any]:
        n_alerts, opened = 0, []
        for fr in self.scenario[self.pos:self.pos + n]:
            fr.frame_id = self.next_id
            out = self.ingest(fr)
            self.pos += 1
            n_alerts += len(out["alerts"])
            opened += out["incidents"]
        if self.pos >= len(self.scenario):
            self.pipeline.context.finalize()
        return {"pos": self.pos, "total": len(self.scenario), "frames": self.pipeline.metrics["frames"],
                "alerts": n_alerts, "incidents": [{"incident_id": i["incident_id"], "status": i["status"],
                                                   "alert": i["alert"]} for i in opened]}


S: State | None = None


_state_lock = Lock()


def state() -> State:
    """The one State. Locked: building it takes seconds on a slow host, and two threads creating it at once (the
    hosted demo's warm start and the first request) gave two States, with the day replayed into the one thrown away."""
    global S
    if S is None:
        with _state_lock:
            if S is None:
                S = State()
    return S


OPEN_PATHS = {"/health", "/ready", "/docs", "/openapi.json", "/docs/oauth2-redirect", "/", "/auth/check"}


def _authorized(key: str | None) -> bool:
    return not settings.api_key or (key is not None and hmac.compare_digest(key, settings.api_key))


def _request_key(headers, cookies) -> str | None:
    return headers.get("x-api-key") or cookies.get("dsa_key")


@app.middleware("http")
async def api_key_guard(request: Request, call_next):
    """With API_KEY set, every API path needs the key (x-api-key header, or the dsa_key cookie the console sets so
    images and the WebSocket carry it too). Health, docs and the console's static files stay open."""
    path = request.url.path
    if settings.api_key and path not in OPEN_PATHS and not path.startswith("/app") and \
            not _authorized(_request_key(request.headers, request.cookies)):
        return JSONResponse({"detail": "missing or invalid API key"}, status_code=401)
    return await call_next(request)


@app.get("/auth/check")
def auth_check(request: Request):
    """Lets the console ask whether a key is required and whether the one it holds is valid."""
    return {"required": bool(settings.api_key),
            "valid": _authorized(_request_key(request.headers, request.cookies))}


@app.middleware("http")
async def access_log(request: Request, call_next):
    rid = request.headers.get("x-request-id", uuid.uuid4().hex[:8])
    t0 = time.perf_counter()
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("unhandled error", extra={"data": {"request_id": rid, "path": request.url.path}})
        raise
    resp.headers["x-request-id"] = rid
    if not request.url.path.startswith("/app"):
        event(log, "request", request_id=rid, method=request.method, path=request.url.path,
              status=resp.status_code, ms=round((time.perf_counter() - t0) * 1000, 1))
    return resp


# ---------------------------------------------------------------- health / ingest / replay
@app.get("/health")
def health():
    _demo_warm_start()  # hosted demo: also start the day replay on the first request if startup didn't
    s = state()
    models = ollama_models(timeout=1.0)
    deps = {"llm": bool(s.llm) and settings.llm_model in models, "vlm": settings.vlm_model in models,
            "vector_index": s.vector is not None, "ollama": bool(models)}
    return {"status": "ok" if all(deps.values()) else "degraded", "dependencies": deps,
            "frames_processed": s.pipeline.metrics["frames"], "property": s.cfg.property_name,
            "durable_incidents": s.durable, "llm_model": settings.llm_model if s.llm else None,
            "demo_replay": settings.demo_replay, **({"warm_start": WARM} if settings.demo_replay else {})}


@app.get("/ready")
def ready():
    return {"ready": state() is not None}


@app.head("/ready", include_in_schema=False)
def ready_head():  # uptime monitors and Render's probe use HEAD
    return Response(status_code=200)


@app.post("/frames")
def post_frame(f: FrameIn):
    s = state()
    tel = Telemetry(f.timestamp, f.telemetry.lat, f.telemetry.lon, f.telemetry.altitude_m, f.telemetry.battery_pct,
                    f.telemetry.heading_deg, f.telemetry.zone, f.telemetry.status)
    return s.ingest(Frame(s.next_id, f.timestamp, f.description, tel, source=f.source))


@app.get("/scenario", response_model=ScenarioOut)
def scenario_status():
    s = state()
    return {"pos": s.pos, "total": len(s.scenario), "frames": s.pipeline.metrics["frames"],
            "alerts": s.pipeline.index.stats()["alerts"]}


@app.post("/scenario/run", response_model=ScenarioOut)
def run_scenario():
    s = state()
    return s.replay(len(s.scenario))


WARM: dict[str, Any] = {"status": "off"}  # hosted demo: is the simulated day replayed yet? (shown in /health)
_warm_lock = Lock()


def _demo_warm_start() -> None:
    """Hosted demo only: replay the simulated day in the background, so a visitor's first page has data (incidents
    waiting for approval, history, alerts) instead of an empty console. Runs once, from startup or from the first
    request, whichever comes first. Local runs start empty. Nothing is approved: incidents wait for a person."""
    if not settings.demo_replay:
        return
    with _warm_lock:
        if WARM["status"] in ("running", "done"):
            return
        WARM.update(status="running", started=datetime.now().isoformat(timespec="seconds"))

    def _go():
        try:
            s = state()
            if s.pos == 0:  # the day not replayed yet (video jobs may already have added frames)
                s.replay(len(s.scenario))
            WARM.update(status="done", finished=datetime.now().isoformat(timespec="seconds"))
        except Exception as e:  # the console still works; the visitor can press Run day
            WARM.update(status="failed", error=f"{type(e).__name__}: {e}"[:300])
            log.exception("demo warm start failed")
    Thread(target=_go, daemon=True).start()


@app.on_event("startup")
def _warm_on_startup():
    _demo_warm_start()


@app.post("/scenario/step", response_model=ScenarioOut)
def step_scenario(body: StepIn):
    return state().replay(body.n)


@app.post("/scenario/reset", response_model=ScenarioOut)
def reset_scenario():
    """Fresh pipeline, drone and incident records (the durable store is cleared too)."""
    global S
    old = state()
    with old.lock:
        if old.store:
            old.store.clear()
        S = State(use_llm=old.use_llm, incident_db=old.incident_db)
        S.seq = old.seq  # keep sequence numbers increasing for connected WebSocket clients
    S.emit("reset", {})
    return {"pos": 0, "total": len(S.scenario), "frames": 0, "alerts": 0}


# ---------------------------------------------------------------- overview / telemetry / entities
def _tracks_out(s: State) -> list[dict[str, Any]]:
    known = {v["label"].lower() for v in s.cfg.known_vehicles}
    alerts = s.pipeline.index.alerts()
    out = []
    for t in sorted(s.pipeline.tracker.tracks.values(), key=lambda t: t.first_seen):
        mins: dict[str, float] = {}
        for (t0, z0, _), (t1, _z, _a) in zip(t.sightings, t.sightings[1:]):
            mins[z0] = round(mins.get(z0, 0.0) + (t1 - t0).total_seconds() / 60, 1)
        out.append({"entity_id": t.entity_id, "object_type": t.object_type, "label": t.label,
                    "first_seen": t.first_seen.isoformat(), "last_seen": t.last_seen.isoformat(), "zone": t.zone,
                    "sightings": len(t.sightings), "entries": [e.isoformat() for e in t.entries],
                    "known": (t.label in known) if t.object_type == "vehicle" else None,
                    "clothing": t.attributes.get("clothing"), "role": t.attributes.get("role"),
                    "zone_minutes": mins,
                    "history": [{"ts": ts.isoformat(), "zone": z, "action": a} for ts, z, a in t.sightings],
                    "alert_ids": [a["alert_id"] for a in alerts if a["entity_id"] == t.entity_id],
                    "possible_match": t.possible_match})
    return out


@app.get("/overview", response_model=OverviewOut)
def overview():
    s = state()
    st = s.pipeline.index.stats()
    recs = list(s.incident_log.values())
    by_status: dict[str, int] = {}
    for r in recs:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    vetoes = sum(1 for r in recs for m in r.get("messages", []) if m["from"] == "safety" and "VETO" in m["content"])
    alerts = s.pipeline.index.alerts()
    per_hour = [{"hour": f"{h:02d}", "alerts": 0, "serious": 0} for h in range(24)]
    for a in alerts:
        h = int(a["ts"][11:13])
        per_hour[h]["alerts"] += 1
        per_hour[h]["serious"] += a["severity_rank"] >= 3
    tracked: dict[str, int] = {}
    for t in s.pipeline.tracker.tracks.values():
        tracked[t.object_type] = tracked.get(t.object_type, 0) + 1
    awaiting = by_status.get("awaiting_approval", 0)
    status = "idle" if not st["frames"] else "action_needed" if awaiting else \
        "attention" if any(a["severity_rank"] >= 3 for a in alerts) else "all_clear"
    serious = sorted((a for a in alerts if a["severity_rank"] >= 3), key=lambda a: a["ts"], reverse=True)[:6]
    return {"property_name": s.cfg.property_name, "drones": 1, "status": status, "frames": st["frames"],
            "total_frames": len(s.scenario), "detections": st["detections"], "tracked_objects": tracked,
            "alerts_by_severity": st["by_severity"], "incidents_by_status": by_status, "awaiting_approval": awaiting,
            "safety_vetoes": vetoes, "drone": s.drone.get_status(), "alerts_per_hour": per_hour,
            "recent_serious": serious, "summary": one_sentence_summary(s.pipeline.index, s.pipeline.tracker)}


@app.get("/telemetry", response_model=list[TelemetryPoint])
def telemetry(limit: int = 5000):
    rows = state().pipeline.index.frames_between(limit=limit)
    return [{"frame_id": r["frame_id"], "ts": r["ts"], "lat": r["lat"], "lon": r["lon"], "altitude_m": r["altitude_m"],
             "battery_pct": r["battery_pct"], "zone": r["zone"], "status": r["drone_status"]} for r in rows]


@app.get("/entities", response_model=list[EntityOut])
def entities(object_type: str | None = None):
    return [e for e in _tracks_out(state()) if not object_type or e["object_type"] == object_type]


@app.get("/entities/{entity_id}", response_model=EntityOut)
def entity(entity_id: str):
    for e in _tracks_out(state()):
        if e["entity_id"].lower() == entity_id.lower():
            return e
    raise HTTPException(404, "unknown entity")


# ---------------------------------------------------------------- learned normality
@app.get("/anomalies")
def anomalies():
    """Unusual activity found by the learned baseline: one record per entity visit, each with the counts behind
    it ("seen on 0 of 14 past days") and the rule alerts that also fired for that entity (if any)."""
    return state().pipeline.anomaly_records()


@app.get("/baseline")
def baseline(kind: list[str] | None = Query(None)):
    """The learned activity profile: share of past days with activity per zone and hour (for a heatmap)."""
    s = state()
    if s.baseline is None:
        raise HTTPException(404, "baseline disabled (USE_BASELINE=0)")
    return s.baseline.profile(kind)


# ---------------------------------------------------------------- alerts / search / agent
@app.get("/alerts", response_model=list[AlertOut])
def get_alerts(min_severity: str | None = None, start: str | None = None, end: str | None = None):
    if min_severity and min_severity.lower() not in {s.value for s in Severity}:
        raise HTTPException(422, f"min_severity must be one of {[s.value for s in Severity]}")
    return state().pipeline.index.alerts(min_severity, start, end)


@app.get("/alerts/{alert_id}/explain")
def explain(alert_id: str):
    s = state()
    if s.pipeline.index.alert(alert_id) is None:
        raise HTTPException(404, "unknown alert")
    return {"alert_id": alert_id.upper(),
            "explanation": explain_alert(alert_id, s.pipeline.index, s.pipeline.tracker, s.cfg),
            "evidence": s.pipeline.index.alert(alert_id)["evidence"]}


@app.get("/query")
def query(term: str | None = None, object_type: str | None = None, zone: str | None = None,
          start: str | None = None, end: str | None = None, limit: int = 100):
    rows = state().pipeline.index.query_detections(term, object_type, zone, start=start, end=end, limit=limit)
    return [{k: r[k] for k in ("frame_id", "ts", "entity_id", "object_type", "label", "action", "zone", "log_line")}
            for r in rows]


@app.get("/search")
def search(q: str, k: int = 5):
    return state().pipeline.index.semantic_search(q, k)


@app.post("/ask", response_model=AskOut)
def ask(body: AskIn):
    s = state()
    t0 = time.perf_counter()
    ans = s.agent.ask(body.question)
    event(log, "agent_answer", mode=ans.mode, tools=ans.tool_calls, seconds=round(time.perf_counter() - t0, 2))
    return {"answer": ans.text, "mode": ans.mode, "tool_calls": ans.tool_calls, "evidence": ans.evidence}


@app.get("/summary")
def summary():
    s = state()
    return {"summary": one_sentence_summary(s.pipeline.index, s.pipeline.tracker)}


@app.get("/report")
def report(section: list[str] | None = Query(None)):
    s = state()
    sections = tuple(section) if section else REPORT_SECTIONS
    bad = [x for x in sections if x not in REPORT_SECTIONS]
    if bad:
        raise HTTPException(422, f"unknown section(s) {bad}; choose from {list(REPORT_SECTIONS)}")
    return {"report": security_report(s.pipeline.index, s.pipeline.tracker, s.cfg, sections)}


# ---------------------------------------------------------------- incidents / drone
@app.get("/incidents", response_model=list[IncidentOut])
def incidents(status: str | None = None):
    recs = sorted(state().incident_log.values(), key=lambda r: r.get("ts") or "")
    return [r for r in recs if status is None or r["status"] == status]


@app.get("/incidents/{incident_id}", response_model=IncidentOut)
def incident(incident_id: str):
    rec = state().incident_log.get(incident_id)
    if rec is None:
        raise HTTPException(404, "unknown incident")
    return rec


@app.post("/incidents/{incident_id}/decision", response_model=IncidentOut)
def decide(incident_id: str, d: DecisionIn):
    s = state()
    with s.lock:  # check and resume under one lock: two simultaneous decisions cannot both pass the check
        rec = s.incident_log.get(incident_id)
        if rec is None:
            raise HTTPException(404, "unknown incident")
        if rec["status"] != "awaiting_approval":
            raise HTTPException(409, f"incident is {rec['status']}")
        st = s.incidents.resume(incident_id, d.approved, d.by, d.note)
        rec = s._record(st)
        s.emit("drone", {"status": s.drone.get_status()})
    event(log, "incident_decision", incident_id=incident_id, approved=d.approved, by=d.by, status=rec["status"])
    return rec


@app.get("/drone", response_model=DroneOut)
def drone():
    s = state()
    return {"status": s.drone.get_status(), "audit": s.drone.audit[-200:], "fail_next": s.drone.fail_next}


@app.post("/drone/inject", response_model=DroneOut)
def inject(body: InjectIn):
    """Demo failure injection. Applied to the live drone, so a pending incident's pre-flight check sees it."""
    s = state()
    with s.lock:
        if body.battery_pct is not None:
            s.drone.state.battery_pct = body.battery_pct
        if body.link_ok is not None:
            s.drone.state.link_ok = body.link_ok
        if body.fail_next is not None:
            s.drone.fail_next = body.fail_next
    s.emit("drone", {"status": s.drone.get_status()})
    event(log, "drone_inject", **body.model_dump(exclude_none=True))
    return drone()


class PruneIn(BaseModel):
    older_than_days: float | None = Field(None, gt=0)


@app.post("/admin/prune")
def prune(body: PruneIn):
    """Data retention: delete frames, detections, alerts, vectors and incident records older than N days
    (relative to now). Uses RETENTION_DAYS when no value is given."""
    s = state()
    days = body.older_than_days or settings.retention_days
    if not days:
        raise HTTPException(422, "give older_than_days or set RETENTION_DAYS")
    with s.lock:
        counts = s.pipeline.index.prune(days)
    event(log, "retention_prune", days=days, **counts)
    return {"older_than_days": days, "deleted": counts}


# ---------------------------------------------------------------- real footage (cached model outputs)
def _footage(s: State) -> dict[str, list[dict]]:
    """Replay each labelled clip through a fresh pipeline from the cached Qwen2.5-VL captions and YOLOv8n boxes
    (the same data docs/EVAL_VLM.md is computed from), so tracking ids and alerts are real pipeline output."""
    if s._footage:
        return s._footage
    labels_p, preds_p, det_p = EVAL_DIR / "labels.json", EVAL_DIR / "vlm_predictions.json", \
        EVAL_DIR / "detector_predictions.json"
    if not (labels_p.exists() and preds_p.exists()):
        return {}
    from datetime import timedelta

    labels = json.loads(labels_p.read_text(encoding="utf-8"))["labels"]
    preds = json.loads(preds_p.read_text(encoding="utf-8"))
    dets = json.loads(det_p.read_text(encoding="utf-8")) if det_p.exists() else {}
    out: dict[str, list[dict]] = {}
    for clip in sorted({lab["clip"] for lab in labels}):
        p = SecurityPipeline(s.cfg, index=FrameIndex())
        t0 = datetime(2026, 11, 25, 23, 30)
        frames = []
        for i, lab in enumerate(x for x in labels if x["clip"] == clip):
            name = Path(lab["frame"]).name
            lat, lon = s.cfg.zone_coords(lab["zone"])
            ts = t0 + timedelta(seconds=4 * i)
            visual = dets.get(lab["frame"])
            r = p.process(Frame(i + 1, ts, preds[lab["frame"]]["caption"],
                                Telemetry(ts, lat, lon, 50, 90, 0, lab["zone"]), lab["frame"], "vlm",
                                visual=json.loads(json.dumps(visual)) if visual else None))
            width = height = None
            try:
                import cv2
                img = cv2.imread(str(ROOT / lab["frame"]))
                if img is not None:
                    height, width = img.shape[:2]
            except Exception:
                pass
            frames.append({
                "index": i + 1, "name": name, "image_url": f"/footage-image/{name}", "width": width,
                "height": height, "ts": ts.isoformat(), "caption": preds[lab["frame"]]["caption"],
                "vlm_latency_s": preds[lab["frame"]].get("latency_s"),
                "boxes": [{k: o[k] for k in ("cls", "raw", "conf", "box")} for o in (visual or {}).get("objects", [])],
                "detections": [{"object_type": d.object_type, "label": d.display_label, "action": d.action,
                                "count": d.count, "entity_id": d.entity_id, "confidence": d.confidence,
                                "verified": d.attributes.get("verified"), "source": d.attributes.get("source", "vlm")}
                               for d in r.detections],
                "alerts": [{"alert_id": a.alert_id, "rule_id": a.rule_id, "severity": a.severity.value,
                            "message": a.message} for a in r.alerts],
                "truth": {k: lab.get(k) for k in ("person", "vehicle", "vehicle_type", "night", "note")}})
        out[clip] = frames
    s._footage = out
    return out


@app.get("/footage", response_model=list[FootageClip])
def footage_clips():
    s = state()
    clips = _footage(s)
    labels = json.loads((EVAL_DIR / "labels.json").read_text(encoding="utf-8"))["labels"] if clips else []
    meta = {lab["clip"]: lab for lab in labels}
    return [{"clip": c, "frames": len(f), "night": bool(meta[c].get("night")), "zone": meta[c]["zone"]}
            for c, f in clips.items()]


@app.get("/footage/{clip}", response_model=list[FootageFrame])
def footage(clip: str):
    clips = _footage(state())
    if clip not in clips:
        raise HTTPException(404, "unknown clip")
    return clips[clip]


@app.get("/footage-image/{name}")
def footage_image(name: str):
    if not re.fullmatch(r"[a-z0-9_]+\.jpg", name):  # only the labelled eval frames, no path traversal
        raise HTTPException(404, "not found")
    path = EVAL_DIR / "frames" / name
    if not path.exists():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/jpeg")


# ---------------------------------------------------------------- video processing jobs
from .video_jobs import VideoJobs  # noqa: E402

VIDEO_DIRS = [ROOT / "data" / "samples" / "videos", ROOT / "runtime" / "uploads"]
def _video_jobs() -> VideoJobs:
    if settings.demo_replay:  # hosted demo: recorded Qwen2.5-VL / YOLO outputs, real pipeline after them
        from .perception.replay import RecordedOutputs, ReplayCaptioner, ReplayDetector
        rec = RecordedOutputs()
        return VideoJobs(lambda: state(), captioner_factory=lambda: ReplayCaptioner(rec),
                         detector_factory=lambda: ReplayDetector(rec))
    return VideoJobs(lambda: state())


VIDEOS = _video_jobs()


class VideoIn(BaseModel):
    source: str = Field(..., description="file name from GET /videos/sources")
    every_s: float = Field(4.0, ge=0.5, le=60)
    max_frames: int = Field(8, ge=1, le=60)
    zone: str = "main_gate"
    start: datetime | None = Field(None, description="time of day the clip stands for (clips have no telemetry)")


def _video_sources() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for d in VIDEO_DIRS:
        if d.exists():
            for f in sorted(d.glob("*.mp4")):
                out.setdefault(f.name, f)
    return out


@app.get("/videos/sources")
def video_sources():
    rows = []
    for name, f in _video_sources().items():
        dur = None
        try:
            import cv2
            cap = cv2.VideoCapture(str(f))
            fps = cap.get(cv2.CAP_PROP_FPS) or 0
            dur = round(cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps, 1) if fps else None
            cap.release()
        except Exception:
            pass
        rows.append({"name": name, "size_mb": round(f.stat().st_size / 1e6, 1), "duration_s": dur,
                     "uploaded": f.parent.name == "uploads"})
    return rows


@app.post("/videos")
def process_video(body: VideoIn):
    src = _video_sources().get(body.source)
    if src is None:  # only listed files: no path traversal
        raise HTTPException(404, "unknown video source")
    if body.zone not in state().cfg.zones:
        raise HTTPException(422, f"unknown zone {body.zone}")
    job = VIDEOS.submit(src, body.source, body.every_s, body.max_frames, body.zone, body.start)
    return VIDEOS.summary(job)


try:  # uploads need python-multipart; without it the rest of the API still works
    try:
        import python_multipart  # noqa: F401  (current import name)
    except ImportError:
        import multipart  # noqa: F401  (older releases)
    from fastapi import File, UploadFile

    @app.post("/videos/upload")
    async def upload_video(file: UploadFile = File(...)):
        if settings.demo_replay:  # a public demo must not take arbitrary uploads, and has no VLM to run them
            raise HTTPException(403, "uploads are disabled in the hosted demo; run it locally to process your own clips")
        name = Path(file.filename or "").name
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,80}\.mp4", name):
            raise HTTPException(422, "upload an .mp4 with a simple file name")
        dest = ROOT / "runtime" / "uploads"
        dest.mkdir(parents=True, exist_ok=True)
        data = await file.read()
        if len(data) > 200 * 1024 * 1024:
            raise HTTPException(413, "video larger than 200 MB")
        (dest / name).write_bytes(data)
        return {"name": name, "size_mb": round(len(data) / 1e6, 1)}
except ImportError:  # pragma: no cover
    pass


@app.get("/videos")
def video_jobs():
    return [VIDEOS.summary(j) for j in sorted(VIDEOS.jobs.values(), key=lambda j: j["created"], reverse=True)]


@app.get("/videos/{job_id}")
def video_job(job_id: str):
    job = VIDEOS.jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown video job")
    return job


@app.get("/videos/{job_id}/frames/{n}.jpg")
def video_frame(job_id: str, n: int):
    job = VIDEOS.jobs.get(job_id)
    if job is None or not (1 <= n <= len(job["frames"])):
        raise HTTPException(404, "not found")
    path = VIDEOS.root / job_id / "frames" / job["frames"][n - 1]["name"]
    if not path.exists():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/videos/{job_id}/source.mp4")
def video_source(job_id: str):
    """The original clip, for playback in the console (FileResponse supports HTTP range requests, so seeking works).
    Looked up by the job's source name among the listed clips only: no path from the client."""
    job = VIDEOS.jobs.get(job_id)
    src = _video_sources().get(job["source"]) if job else None
    if src is None:
        raise HTTPException(404, "not found")
    return FileResponse(src, media_type="video/mp4")


@app.get("/videos/locate/{incident_id}")
def video_locate(incident_id: str):
    """Which processed clip, and which moment in it, raised this incident (for "watch the footage")."""
    for job in VIDEOS.jobs.values():
        for f in job["frames"]:
            if any(i["incident_id"] == incident_id for i in f["incidents"]):
                return {"job_id": job["job_id"], "source": job["source"], "index": f["index"],
                        "offset_s": f["offset_s"]}
    raise HTTPException(404, "no processed video for this incident")


@app.get("/videos/{job_id}/annotated.mp4")
def video_annotated(job_id: str):
    job = VIDEOS.jobs.get(job_id)
    path = VIDEOS.root / job_id / "annotated.mp4"
    if job is None or not path.exists():
        raise HTTPException(404, "not ready")
    return FileResponse(path, media_type="video/mp4", filename=f"{job_id}_{job['source']}")


# ---------------------------------------------------------------- live events
@app.get("/events", response_model=list[EventOut])
def recent_events(limit: int = Query(200, ge=1, le=2000)):
    """The most recent backend events, oldest first: lets a client that opens later show history, then
    continue from the last seq over /ws."""
    s = state()
    with s._ev_lock:
        ev = list(s.events)[-limit:]
    return json.loads(json.dumps(ev, default=str))


@app.get("/site", response_model=SiteOut)
def site():
    s = state()
    alerts = s.pipeline.index.alerts()
    st = s.drone.get_status()
    zones = []
    for key, z in s.cfg.zones.items():
        lat, lon = s.cfg.zone_coords(key)
        za = [a for a in alerts if a["zone"] == key]
        zones.append({"key": key, "name": z.display, "lat": lat, "lon": lon, "restricted": z.restricted,
                      "adjacent": list(z.adjacent), "alerts": len(za),
                      "serious_alerts": sum(a["severity_rank"] >= 3 for a in za)})
    return {"property_name": s.cfg.property_name, "center": {"lat": s.cfg.center_lat, "lon": s.cfg.center_lon},
            "geofence_radius_m": s.cfg.geofence_radius_m, "max_altitude_m": s.cfg.max_altitude_m,
            "night_hours": f"{s.cfg.night_start:%H:%M}-{s.cfg.night_end:%H:%M}", "zones": zones,
            "drone_zone": st["zone"], "drone_status": st["status"]}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    """Pushes every backend event (frame, alert, incident, drone, reset) as JSON. Clients may send
    {"since": seq} to resume after a reconnect."""
    if not _authorized(_request_key(websocket.headers, websocket.cookies)):
        await websocket.close(code=4401)  # policy: API key required
        return
    await websocket.accept()
    s = state()
    last = s.seq
    await websocket.send_json({"type": "hello", "seq": last, "data": {"pos": s.pos, "total": len(s.scenario)}})
    try:
        while True:
            try:
                msg = await asyncio.wait_for(websocket.receive_json(), timeout=0.25)
                if isinstance(msg, dict) and isinstance(msg.get("since"), int):
                    last = msg["since"]
            except asyncio.TimeoutError:
                pass
            s = state()  # a reset replaces the state object
            for e in s.events_after(last):
                await websocket.send_text(json.dumps(e, default=str))
                last = e["seq"]
    except WebSocketDisconnect:
        return


# ---------------------------------------------------------------- React console (built files)
@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def root():
    return RedirectResponse("/app/" if (FRONTEND_DIST / "index.html").exists() else "/docs")


@app.get("/app", include_in_schema=False)
@app.get("/app/{path:path}", include_in_schema=False)
def frontend(path: str = ""):
    """Serves frontend/dist; unknown paths return index.html so client-side routes deep-link."""
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        raise HTTPException(404, "frontend not built: run `npm install && npm run build` in frontend/")
    target = (FRONTEND_DIST / path).resolve()
    if path and target.is_file() and FRONTEND_DIST.resolve() in target.parents:
        return FileResponse(target)
    return FileResponse(index)
