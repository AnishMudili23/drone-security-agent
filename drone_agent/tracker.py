"""Entity memory: give detections persistent identities across frames.

* Vehicles are re-identified by signature (colour + make + model, or colour +
  type). Each *entry* is recorded so the agent can say
  "Blue Ford F150 entered 2 times today (11:58, 18:30)".
* People are re-identified by zone (or an adjacent zone) + compatible clothing
  (perception/clothing.py) within a short time window, which gives a dwell time used by the loitering rule.

This is the long-lived context that lets the agent reason "throughout the
video" instead of frame-by-frame.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .config import PropertyConfig
from .models import Detection
from .perception.clothing import clothing_compatible, clothing_specific
from .perception.detector import cosine

ENTRY_ACTIONS = {"entering"}
# Appearance split threshold for vehicles (scripts/eval_reid.py: midpoint of same/different means - margin).
# People are never split by appearance (lighting changes too much between frames).
VEHICLE_SPLIT_SIM = 0.78
PERSON_MATCH_WINDOW = timedelta(minutes=10)
# Beyond the match window a person is never merged (no face re-ID), but a returning person with the same
# *specific* clothing in the same or an adjacent zone within this window gets a soft "possibly the same as" link.
PERSON_LINK_WINDOW = timedelta(hours=3)


@dataclass
class Track:
    entity_id: str
    object_type: str
    label: str
    first_seen: datetime
    last_seen: datetime
    zone: str
    first_seen_in_zone: datetime
    attributes: dict = field(default_factory=dict)
    sightings: list[tuple[datetime, str, str | None]] = field(default_factory=list)  # (ts, zone, action)
    appearance: list[float] | None = None  # running mean visual descriptor (real frames only)
    entries: list[datetime] = field(default_factory=list)
    last_frame: int | None = None  # frame that last updated this track
    possible_match: dict | None = None  # soft link to an earlier person track (never merged), see _soft_link

    @property
    def dwell_minutes(self) -> float:
        return (self.last_seen - self.first_seen_in_zone).total_seconds() / 60

    def summary(self) -> str:
        times = ", ".join(t.strftime("%H:%M") for t in self.entries)
        s = f"{self.entity_id} {self.label}: seen {len(self.sightings)}x " \
            f"{self.first_seen:%H:%M}-{self.last_seen:%H:%M}, last at {self.zone}"
        if self.entries:
            s += f"; entered {len(self.entries)}x ({times})"
        if self.possible_match:
            s += f"; possibly the same person as {self.possible_match['entity_id']} ({self.possible_match['reason']})"
        return s


class EntityTracker:
    def __init__(self, cfg: PropertyConfig):
        self.cfg = cfg
        self.tracks: dict[str, Track] = {}
        self._counters = {"vehicle": 0, "person": 0, "animal": 0, "package": 0}

    def _new_id(self, otype: str) -> str:
        self._counters[otype] = self._counters.get(otype, 0) + 1
        prefix = {"vehicle": "V", "person": "P", "animal": "A", "package": "K"}.get(otype, "X")
        return f"{prefix}{self._counters[otype]:03d}"

    # ---- matching -----------------------------------------------------------
    def _match(self, d: Detection, ts: datetime, frame_id: int | None = None) -> Track | None:
        candidates = [t for t in self.tracks.values() if t.object_type == d.object_type]
        if d.object_type == "vehicle":
            app = d.attributes.get("appearance")
            for t in candidates:
                if app is not None and t.appearance is not None and t.label == d.label \
                        and cosine(app, t.appearance) < VEHICLE_SPLIT_SIM:
                    continue  # same words, clearly different look -> a different vehicle
                if t.label == d.label and d.label not in {"vehicle", "car", "suv", "van", "truck"}:
                    return t
                # generic labels ("black suv") only match within a short window
                if t.label == d.label and ts - t.last_seen <= PERSON_MATCH_WINDOW:
                    return t
            return None
        if d.object_type in {"person", "animal"}:
            best = None
            for t in candidates:
                if ts - t.last_seen > PERSON_MATCH_WINDOW:
                    continue
                if frame_id is not None and t.last_frame == frame_id:
                    continue  # already claimed by another detection in this frame -> a second person
                if d.object_type == "animal" and t.label != d.label:
                    continue
                zone_cfg = self.cfg.zones.get(t.zone)
                near = t.zone == d.zone or (zone_cfg is not None and d.zone in zone_cfg.adjacent)
                if not near:
                    continue
                # "dark coat" / "dark jacket" / "jacket" is one walker; "red" vs "blue jacket" is two
                if not clothing_compatible(t.attributes.get("clothing"), d.attributes.get("clothing")):
                    continue
                if best is None or t.last_seen > best.last_seen:
                    best = t
            return best
        return None  # packages: always new

    # ---- update -------------------------------------------------------------
    def update(self, d: Detection, ts: datetime, frame_id: int | None = None) -> Track:
        t = self._match(d, ts, frame_id)
        app = d.attributes.pop("appearance", None)  # keep the big vector out of attributes and the index
        if t is None:
            t = Track(self._new_id(d.object_type), d.object_type, d.label, ts, ts, d.zone, ts,
                      dict(d.attributes))
            if d.object_type == "person":
                t.possible_match = self._soft_link(d, ts)
            self.tracks[t.entity_id] = t
        else:
            if d.zone != t.zone:
                t.zone = d.zone
                t.first_seen_in_zone = ts
            t.last_seen = ts
            for k, v in d.attributes.items():
                t.attributes.setdefault(k, v)
        t.sightings.append((ts, d.zone, d.action))
        t.last_frame = frame_id
        if app is not None:
            t.appearance = app if t.appearance is None else \
                [0.7 * a + 0.3 * b for a, b in zip(t.appearance, app)]
        if d.object_type == "vehicle" and d.action in ENTRY_ACTIONS:
            gap = timedelta(minutes=self.cfg.vehicle_visit_gap_minutes)
            if not t.entries or ts - t.entries[-1] > gap:
                t.entries.append(ts)
        d.entity_id = t.entity_id
        return t

    def _soft_link(self, d: Detection, ts: datetime) -> dict | None:
        """A person who returns after the match window gets a NEW identity (people are never merged on
        clothing words alone), plus a note pointing at the most recent earlier person who wore the same specific
        clothing in the same or an adjacent zone within PERSON_LINK_WINDOW. Memory and explanations can say
        "possibly the same person as P001"; rules and alerts ignore it."""
        clothing = d.attributes.get("clothing")
        if not clothing_specific(clothing):
            return None
        best = None
        for t in self.tracks.values():
            if t.object_type != "person" or not (PERSON_MATCH_WINDOW < ts - t.last_seen <= PERSON_LINK_WINDOW):
                continue
            other = t.attributes.get("clothing")
            if not clothing_specific(other) or not clothing_compatible(other, clothing):
                continue
            zone_cfg = self.cfg.zones.get(t.zone)
            if not (t.zone == d.zone or (zone_cfg is not None and d.zone in zone_cfg.adjacent)):
                continue
            if best is None or t.last_seen > best.last_seen:
                best = t
        if best is None:
            return None
        gap = int((ts - best.last_seen).total_seconds() // 60)
        return {"entity_id": best.entity_id, "last_seen": best.last_seen.isoformat(), "gap_min": gap,
                "reason": f"same clothing ({best.attributes.get('clothing')} / {clothing}), "
                          f"{'same' if best.zone == d.zone else 'adjacent'} zone, {gap} min later"}

    def get(self, entity_id: str | None) -> Track | None:
        return self.tracks.get(entity_id) if entity_id else None

    def entries_on(self, entity_id: str, day) -> list[datetime]:
        t = self.tracks.get(entity_id)
        return [e for e in t.entries if e.date() == day] if t else []

    def summaries(self, object_type: str | None = None) -> list[str]:
        return [t.summary() for t in self.tracks.values()
                if object_type is None or t.object_type == object_type]
