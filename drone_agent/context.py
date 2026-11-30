"""Hierarchical context management for the analyst agent.

A day of patrol is thousands of frames - far more than fits in a small local
LLM's context window. Instead of stuffing raw frames into the prompt we keep:

    L0  recent window    - last N frame captions verbatim (what is happening now)
    L1  segment memory   - one compact summary per `segment_minutes` of video
    L2  entity memory    - tracked vehicles/people with sightings and entry counts
    +   open alerts      - the most severe alerts so far

`build()` renders these into a prompt block under a character budget, dropping
the oldest L1 segments first. Anything not in the prompt is still reachable via
the agent's index tools (exact recall), so context stays small *and* complete.
"""
from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from .config import PropertyConfig
from .models import Alert, FrameResult
from .tracker import EntityTracker


@dataclass
class Segment:
    start: datetime
    end: datetime | None = None
    frames: int = 0
    objects: Counter = field(default_factory=Counter)
    notable: list[str] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    summary: str = ""

    def template_summary(self) -> str:
        end = self.end or self.start
        span = f"{self.start:%H:%M}-{end:%H:%M}"
        if not self.objects and not self.alerts:
            return f"{span}: {self.frames} frames, no activity."
        objs = ", ".join(f"{n} {k}" for k, n in self.objects.most_common())
        s = f"{span}: {self.frames} frames; seen {objs}."
        if self.notable:
            s += " Notable: " + " ".join(self.notable[:4])
        if self.alerts:
            s += " Alerts: " + "; ".join(f"{a.rule_id}({a.severity.value}) {a.timestamp:%H:%M}" for a in self.alerts[:4])
        return s


class ContextManager:
    def __init__(self, cfg: PropertyConfig, tracker: EntityTracker, window: int = 12,
                 segment_minutes: int = 60, max_chars: int = 6000,
                 segment_summarizer: Callable[[Segment], str] | None = None):
        self.cfg = cfg
        self.tracker = tracker
        self.recent: deque[str] = deque(maxlen=window)
        self.segment_len = timedelta(minutes=segment_minutes)
        self.max_chars = max_chars
        self.segments: list[Segment] = []
        self.current: Segment | None = None
        self.alerts: list[Alert] = []
        self.summarize_segment = segment_summarizer
        self.frames_seen = 0

    # ---- ingest -------------------------------------------------------------
    def on_frame(self, r: FrameResult) -> None:
        ts = r.frame.timestamp
        if self.current is None:
            self.current = Segment(start=ts.replace(minute=0, second=0, microsecond=0))
        elif ts >= self.current.start + self.segment_len:
            self._close_segment()
            self.current = Segment(start=ts.replace(minute=0, second=0, microsecond=0))
        seg = self.current
        seg.frames += 1
        seg.end = ts
        self.frames_seen += 1
        for d in r.detections:
            seg.objects[d.object_type if d.object_type != "vehicle" else d.label] += d.count
        seg.notable.extend(r.logs[:2] if r.detections else [])
        seg.alerts.extend(r.alerts)
        self.alerts.extend(r.alerts)
        self.recent.append(f"{ts:%H:%M} [{r.frame.telemetry.zone}] {r.frame.description}")

    def _close_segment(self) -> None:
        seg = self.current
        if seg is None:
            return
        seg.summary = seg.template_summary()
        if self.summarize_segment and (seg.alerts or seg.objects):
            try:
                seg.summary = self.summarize_segment(seg) or seg.summary
            except Exception:
                pass  # LLM optional; keep template summary
        self.segments.append(seg)

    def finalize(self) -> None:
        if self.current is not None and (not self.segments or self.segments[-1] is not self.current):
            self._close_segment()
            self.current = None

    def all_segments(self) -> list[Segment]:
        segs = list(self.segments)
        if self.current is not None:
            # the open hour is still growing: render it fresh every time, never cache its summary
            self.current.summary = self.current.template_summary()
            segs.append(self.current)
        return segs

    # ---- render -------------------------------------------------------------
    def build(self, max_chars: int | None = None) -> str:
        budget = max_chars or self.max_chars
        head = [f"PROPERTY: {self.cfg.property_name}. Night hours "
                f"{self.cfg.night_start:%H:%M}-{self.cfg.night_end:%H:%M}. Known vehicles: "
                + ", ".join(v["label"] for v in self.cfg.known_vehicles) + f". Frames processed: {self.frames_seen}."]
        serious = sorted(self.alerts, key=lambda a: (-a.severity.rank, a.timestamp))[:6]
        if serious:
            head.append("TOP ALERTS:\n" + "\n".join(f"- {a.timestamp:%H:%M} {a.severity.value.upper()} {a.message}"
                                                    for a in serious))
        ents = self.tracker.summaries("vehicle") + self.tracker.summaries("person")[-6:]
        if ents:
            head.append("ENTITY MEMORY:\n" + "\n".join(f"- {e}" for e in ents[:15]))
        tail = "RECENT FRAMES:\n" + "\n".join(self.recent) if self.recent else ""

        fixed = "\n\n".join(head) + "\n\n" + tail
        remaining = budget - len(fixed) - 40
        seg_lines: list[str] = []
        for seg in reversed(self.all_segments()):  # newest first, drop oldest when over budget
            line = f"- {seg.summary or seg.template_summary()}"
            if remaining - len(line) < 0:
                seg_lines.append(f"- ({len(self.all_segments()) - len(seg_lines)} older segments omitted; use tools)")
                break
            seg_lines.append(line)
            remaining -= len(line) + 1
        timeline = "TIMELINE (segment summaries):\n" + "\n".join(reversed(seg_lines)) if seg_lines else ""
        out = "\n\n".join(p for p in ["\n\n".join(head), timeline, tail] if p)
        return out[:budget]
