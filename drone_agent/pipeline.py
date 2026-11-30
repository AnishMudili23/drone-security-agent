"""The real-time processing loop.

    Frame(+telemetry) ─▶ perceive ─▶ track ─▶ index ─▶ rules ─▶ alerts ─▶ context
                          (caption     (entity    (SQLite    (deterministic,  (optional LLM
                           parser)      memory)    + Chroma)  cooldown)        analyst note)

Each stage is a plain object with one job, so stages can be swapped (e.g. a
YOLO detector instead of the caption parser) or moved to separate services
(see docs/ARCHITECTURE.md, "Scaling to production").
"""
from __future__ import annotations

import time
from datetime import timedelta
from typing import Callable, Iterable

from .config import PropertyConfig
from .context import ContextManager
from .index import FrameIndex
from .models import Alert, Detection, Frame, FrameResult
from .perception import CaptionParser
from .perception.fusion import fuse
from .rules import RuleEngine
from .tracker import EntityTracker

VISIT_GAP = timedelta(minutes=90)  # sightings closer than this belong to the same visit

ACTION_PHRASE = {
    None: "spotted at", "parked": "spotted at", "entering": "entering via", "exiting": "exiting via",
    "stopped": "stopped at", "delivering": "delivering a package at", "crossing": "crossing",
    "climbing": "climbing", "carrying": "carrying an item at", "walking": "walking near",
    "standing": "standing at", "running": "running near", "crouching": "crouching near",
    "idling": "idling at", "loitering": "loitering at", "tampering": "tampering with",
}


class SecurityPipeline:
    def __init__(self, cfg: PropertyConfig, index: FrameIndex | None = None,
                 alert_reviewer: Callable[[Alert, str], str] | None = None,
                 on_result: Callable[[FrameResult], None] | None = None,
                 segment_summarizer=None, baseline=None):
        self.cfg = cfg
        self.baseline = baseline  # learned normality (drone_agent.baseline); context only, never decides alerts
        self.anomalies: list[dict] = []
        self._open_anomaly: dict[str, dict] = {}
        self.parser = CaptionParser(cfg)
        self.tracker = EntityTracker(cfg)
        self.rules = RuleEngine(cfg)
        self.index = index or FrameIndex()
        self.context = ContextManager(cfg, self.tracker, segment_summarizer=segment_summarizer)
        self.alert_reviewer = alert_reviewer  # LLM hook for HIGH/CRITICAL alerts
        self.on_result = on_result
        self.metrics = {"frames": 0, "seconds": 0.0}

    def log_line(self, d: Detection, frame: Frame) -> str:
        zone = self.cfg.zone_display(d.zone)
        phrase = ACTION_PHRASE.get(d.action, f"{d.action} at")
        line = f"{d.display_label} {phrase} {zone}, {frame.timestamp:%H:%M}."
        track = self.tracker.get(d.entity_id)
        if d.object_type == "vehicle" and d.action == "entering" and track and len(track.entries) > 1:
            line = line[:-1] + f" (entry #{len(track.entries)} today)."
        return line

    def process(self, frame: Frame, commit: bool = True) -> FrameResult:
        t0 = time.perf_counter()
        dets = self.parser.parse(frame.description, frame.telemetry.zone)
        dets = fuse(dets, frame.visual, frame.telemetry.zone)  # detector second opinion (real frames only)
        for d in dets:
            self.tracker.update(d, frame.timestamp, frame.frame_id)
        logs = [self.log_line(d, frame) for d in dets]
        alerts = self.rules.evaluate(frame, dets, self.tracker)  # rules need only entity memory
        anomalies = self._assess_normality(frame, dets, alerts) if self.baseline is not None else []
        tag = "night" if self.cfg.is_night(frame.timestamp.time()) else "daytime"
        self.index.add_frame(frame, dets, logs, commit=commit, alerts=alerts, tags=tag)
        result = FrameResult(frame, dets, logs, alerts, anomalies)
        self.context.on_frame(result)
        for a in alerts:
            if self.alert_reviewer and a.severity.rank >= 3:
                try:
                    a.analyst_note = self.alert_reviewer(a, self.context.build(3000))
                except Exception as e:  # LLM failures never block alerting
                    a.analyst_note = f"(analyst unavailable: {type(e).__name__})"
            self.index.add_alert(a, commit=commit)
        self.metrics["frames"] += 1
        self.metrics["seconds"] += time.perf_counter() - t0
        if self.on_result:
            self.on_result(result)
        return result

    def _assess_normality(self, frame: Frame, dets: list[Detection], alerts: list[Alert]) -> list[dict]:
        """Score each detection against the learned baseline. Adds context to detections and alerts and returns
        new anomalies: one per entity per visit (sightings within VISIT_GAP extend the same finding, so a
        loiterer seen in 4 frames, or a truck entering, parking and leaving, is one finding)."""
        found = []
        for d, a in zip(dets, self.baseline.assess_frame(dets, frame.timestamp, self.cfg)):
            d.attributes["normality"] = a
            linked = [al.alert_id for al in alerts if al.entity_id and al.entity_id == d.entity_id]
            for al in alerts:
                if al.entity_id and al.entity_id == d.entity_id:
                    al.evidence["normality"] = {k: a.get(k) for k in
                                                ("summary", "unusual", "days_seen", "days_seen_daypart", "days",
                                                 "daypart", "label_days", "regular")}
            if not a["unusual"]:
                continue
            key = d.entity_id or d.label
            prev = self._open_anomaly.get(key)
            if prev is not None and frame.timestamp - prev["_last"] <= VISIT_GAP:
                prev["_last"] = frame.timestamp
                prev["last_seen"] = frame.timestamp.isoformat()
                prev["sightings"] += 1
                prev["zones"] = sorted(set(prev["zones"]) | {d.zone})
                prev["alert_ids"] += [x for x in linked if x not in prev["alert_ids"]]
                continue
            rec = {"anomaly_id": f"ANM-{len(self.anomalies) + 1:04d}", "ts": frame.timestamp.isoformat(),
                   "last_seen": frame.timestamp.isoformat(), "sightings": 1, "frame_id": frame.frame_id,
                   "entity_id": d.entity_id, "label": d.display_label, "kind": a["kind"], "zone": d.zone, "zones": [d.zone],
                   "summary": a["summary"], "score": a["score"], "p": a["p"], "days": a["days"],
                   "alert_ids": linked, "_last": frame.timestamp}
            self._open_anomaly[key] = rec
            self.anomalies.append(rec)
            found.append(rec)
        return found

    def anomaly_records(self) -> list[dict]:
        """Anomalies without internal fields (for the API, agent and reports)."""
        out = []
        for r in self.anomalies:
            rec = {k: v for k, v in r.items() if not k.startswith("_")}
            rec["caught_by_rules"] = bool(rec["alert_ids"])
            out.append(rec)
        return out

    def run(self, frames: Iterable[Frame], realtime_delay: float = 0.0) -> list[FrameResult]:
        results = []
        for f in frames:
            # batch replay: SQLite commits and vector embeddings are grouped (64 frames) instead of per frame;
            # rules and alerts still run frame by frame, and searches flush pending vectors first
            results.append(self.process(f, commit=False))
            if realtime_delay:
                time.sleep(realtime_delay)
        self.index.commit()
        self.context.finalize()
        return results
