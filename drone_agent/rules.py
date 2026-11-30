"""Predefined security & safety alert rules.

Each rule is a small, explainable function over (frame, detections, entity
memory, telemetry). Rules are deterministic on purpose: alerts must be
reproducible and auditable; the LLM is used *after* a rule fires to add an
analyst note / recommendation, never to decide whether an alert exists.

Rule set (first drafted by Claude Code from the problem statement, then tuned
against the scenario and tests):

| id                    | trigger                                                     | severity |
|-----------------------|-------------------------------------------------------------|----------|
| INTRUSION             | person climbing / tampering / masked in restricted area     | critical |
| LOITERING             | person says "loitering" or dwells >= loiter_minutes in zone | high     |
| NIGHT_PERSON          | any person during night hours                               | high     |
| RESTRICTED_ZONE       | person in a zone restricted at that time                    | medium/high |
| UNKNOWN_VEHICLE_NIGHT | non-whitelisted vehicle at night (escalates if no plates)   | high/critical |
| VEHICLE_LOITERING     | unknown vehicle idling/stopped >= loiter_minutes             | high     |
| REPEAT_VEHICLE        | non-whitelisted vehicle enters >= 2 times in one day        | low      |
| BATTERY_LOW           | drone battery below threshold                               | medium   |
| ALTITUDE_LIMIT        | altitude above legal / configured ceiling                   | medium   |
| GEOFENCE_BREACH       | drone outside property geofence                             | high     |
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Iterable

from .config import PropertyConfig
from .models import Alert, Detection, Frame, Severity
from .tracker import EntityTracker

SUSPICIOUS_ACTIONS = {"climbing", "tampering"}
DWELL_ACTIONS = {"loitering", "standing", "crouching", "idling", "stopped", None}

RECOMMENDATIONS = {
    "INTRUSION": "Dispatch drone to hold position over intruder, start recording, notify security and police.",
    "LOITERING": "Hover drone at the gate with spotlight, play audio warning, notify owner with live view.",
    "NIGHT_PERSON": "Verify identity via live feed; notify on-call guard if not recognised.",
    "RESTRICTED_ZONE": "Notify site security; check access schedule for authorised personnel.",
    "UNKNOWN_VEHICLE_NIGHT": "Capture plate/vehicle images from low altitude; notify owner and guard.",
    "VEHICLE_LOITERING": "Orbit the vehicle to capture plates and occupants; notify guard.",
    "REPEAT_VEHICLE": "Log for owner review; add to known-vehicles list if expected.",
    "BATTERY_LOW": "Return to dock; coverage gap until recharge - consider fixed cameras for blind spots.",
    "ALTITUDE_LIMIT": "Descend below ceiling; review flight plan.",
    "GEOFENCE_BREACH": "Return inside geofence immediately; check GPS / wind drift.",
}
# a more specific alert on the same entity in the same frame hides the generic one
SUPERSEDES = {
    "INTRUSION": {"NIGHT_PERSON", "RESTRICTED_ZONE", "LOITERING"},
    "LOITERING": {"NIGHT_PERSON"},
    "RESTRICTED_ZONE": {"NIGHT_PERSON"},
    "VEHICLE_LOITERING": {"UNKNOWN_VEHICLE_NIGHT"},
}


@dataclass
class Candidate:
    rule_id: str
    severity: Severity
    message: str
    zone: str
    entity_id: str | None = None
    evidence: dict = field(default_factory=dict)  # the rule's own inputs: what made it fire


# Plain-English trigger for each rule, used when explaining an alert ("why was this suspicious?").
RULE_TRIGGERS = {
    "INTRUSION": "any person climbing or tampering (in any zone, at any time); or a masked or crouching person in a zone "
                 "that is restricted at that time",
    "LOITERING": "a person confirmed as loitering, or staying in one zone for at least the loiter threshold",
    "NIGHT_PERSON": "any confirmed person during night hours",
    "RESTRICTED_ZONE": "a confirmed person in a zone that is restricted at that time",
    "UNKNOWN_VEHICLE_NIGHT": "a vehicle not on the known-vehicles list at night (critical with no plates + lights off)",
    "VEHICLE_LOITERING": "an unknown vehicle idling or stopped in one zone for at least the loiter threshold",
    "REPEAT_VEHICLE": "an unknown vehicle entering two or more times in one day",
    "BATTERY_LOW": "drone battery below the configured threshold while not docked",
    "ALTITUDE_LIMIT": "drone altitude above the configured ceiling",
    "GEOFENCE_BREACH": "drone farther from the property centre than the geofence radius",
}


RuleFn = Callable[[Frame, list[Detection], EntityTracker, PropertyConfig], Iterable[Candidate]]


def _hhmm(ts: datetime) -> str:
    return ts.strftime("%H:%M")


def _unconfirmed(frame, d: Detection, tracker: EntityTracker, min_sightings: int = 2) -> bool:
    """Temporal confirmation for real-VLM frames: a small VLM occasionally hallucinates a person
    in one frame (e.g. 'people in casual clothing' in a 100 m top-down shot). Non-critical
    alerts wait until the tracker has seen the entity in >= 2 frames; CRITICAL rules don't wait."""
    if frame.source != "vlm":
        return False
    if d.attributes.get("verified"):  # object detector independently agrees -> no need to wait
        return False
    track = tracker.get(d.entity_id)
    return track is None or len(track.sightings) < min_sightings


def _distance_m(lat1, lon1, lat2, lon2) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---- people -----------------------------------------------------------------
def rule_intrusion(frame, dets, tracker, cfg):
    t = frame.timestamp.time()
    for d in dets:
        if d.object_type != "person":
            continue
        masked_restricted = d.attributes.get("masked") and cfg.zone_restricted_now(d.zone, t)
        crouch_restricted = d.action == "crouching" and cfg.zone_restricted_now(d.zone, t)
        if d.action in SUSPICIOUS_ACTIONS or masked_restricted or crouch_restricted:
            what = {"climbing": "climbing", "tampering": "tampering with", "crouching": "crouching in"}.get(
                d.action, "masked at")
            trigger = d.action if d.action in SUSPICIOUS_ACTIONS else ("masked" if masked_restricted else "crouching")
            yield Candidate("INTRUSION", Severity.CRITICAL,
                            f"Possible intrusion: {d.display_label.lower()} {what} "
                            f"{cfg.zone_display(d.zone)}, {_hhmm(frame.timestamp)}.", d.zone, d.entity_id,
                            {"trigger": trigger, "zone_restricted_now": cfg.zone_restricted_now(d.zone, t)})


def rule_loitering(frame, dets, tracker, cfg):
    for d in dets:
        if d.object_type != "person":
            continue
        track = tracker.get(d.entity_id)
        dwell = track.dwell_minutes if track else 0
        # the word "loitering" from a single unverified VLM frame is not enough (same guard as NIGHT_PERSON);
        # measured dwell already needs >= 2 sightings
        said_loitering = d.action == "loitering" and not _unconfirmed(frame, d, tracker)
        if said_loitering or (d.action in DWELL_ACTIONS and dwell >= cfg.loiter_minutes):
            since = track.first_seen_in_zone if track else frame.timestamp
            extra = f" (for {dwell:.0f} min)" if dwell >= 1 else ""
            yield Candidate("LOITERING", Severity.HIGH,
                            f"Person loitering at {cfg.zone_display(d.zone)}, {_hhmm(since)}{extra}.",
                            d.zone, d.entity_id,
                            {"trigger": "described as loitering" if said_loitering else "dwell time",
                             "dwell_min": round(dwell, 1), "loiter_threshold_min": cfg.loiter_minutes,
                             "in_zone_since": _hhmm(since)})


def rule_night_person(frame, dets, tracker, cfg):
    if not cfg.is_night(frame.timestamp.time()):
        return
    for d in dets:
        if d.object_type == "person" and not _unconfirmed(frame, d, tracker):
            yield Candidate("NIGHT_PERSON", Severity.HIGH,
                            f"{d.display_label} detected at {cfg.zone_display(d.zone)} during night hours, "
                            f"{_hhmm(frame.timestamp)}.", d.zone, d.entity_id, {"trigger": "person at night"})


def rule_restricted_zone(frame, dets, tracker, cfg):
    t = frame.timestamp.time()
    for d in dets:
        if d.object_type == "person" and cfg.zone_restricted_now(d.zone, t) and not _unconfirmed(frame, d, tracker):
            sev = Severity.HIGH if cfg.is_night(t) else Severity.MEDIUM
            z = cfg.zones.get(d.zone)
            yield Candidate("RESTRICTED_ZONE", sev,
                            f"{d.display_label} in restricted area ({cfg.zone_display(d.zone)}), "
                            f"{_hhmm(frame.timestamp)}.", d.zone, d.entity_id,
                            {"trigger": "person in restricted zone", "restricted": z.restricted if z else None})


# ---- vehicles ---------------------------------------------------------------
def rule_unknown_vehicle_night(frame, dets, tracker, cfg):
    if not cfg.is_night(frame.timestamp.time()):
        return
    for d in dets:
        zone_cfg = cfg.zones.get(d.zone)
        # in a designated parking zone, only vehicles actively doing something are suspicious at night
        parked_where_allowed = zone_cfg is not None and zone_cfg.night_parking and \
            d.action not in {"entering", "idling", "loitering"}
        if d.object_type == "vehicle" and not cfg.is_known_vehicle(d.label) and d.action != "exiting" \
                and not parked_where_allowed and not _unconfirmed(frame, d, tracker):
            flags = [f for f, k in (("no visible plates", "no_plates"), ("headlights off", "lights_off"))
                     if d.attributes.get(k)]
            sev = Severity.CRITICAL if len(flags) >= 2 else Severity.HIGH
            suffix = f" ({', '.join(flags)})" if flags else ""
            yield Candidate("UNKNOWN_VEHICLE_NIGHT", sev,
                            f"Unknown {d.display_label} at {cfg.zone_display(d.zone)} at night{suffix}, "
                            f"{_hhmm(frame.timestamp)}.", d.zone, d.entity_id,
                            {"trigger": "unknown vehicle at night", "known_vehicle": False, "flags": flags})


def rule_vehicle_loitering(frame, dets, tracker, cfg):
    for d in dets:
        if d.object_type != "vehicle" or cfg.is_known_vehicle(d.label):
            continue
        track = tracker.get(d.entity_id)
        if track and d.action in {"idling", "stopped", "loitering"} and track.dwell_minutes >= cfg.loiter_minutes:
            yield Candidate("VEHICLE_LOITERING", Severity.HIGH,
                            f"{d.display_label} idling at {cfg.zone_display(d.zone)} for "
                            f"{track.dwell_minutes:.0f} min, since {_hhmm(track.first_seen_in_zone)}.",
                            d.zone, d.entity_id,
                            {"trigger": "dwell time", "dwell_min": round(track.dwell_minutes, 1),
                             "loiter_threshold_min": cfg.loiter_minutes})


def rule_repeat_vehicle(frame, dets, tracker, cfg):
    for d in dets:
        if d.object_type != "vehicle" or d.action != "entering" or cfg.is_known_vehicle(d.label):
            continue
        entries = tracker.entries_on(d.entity_id, frame.timestamp.date())
        if len(entries) >= 2 and entries[-1] == frame.timestamp:
            times = ", ".join(_hhmm(e) for e in entries)
            word = {2: "twice"}.get(len(entries), f"{len(entries)} times")
            yield Candidate("REPEAT_VEHICLE", Severity.LOW,
                            f"{d.display_label} entered {word} today ({times}).", d.zone,
                            f"{d.entity_id}#{len(entries)}", {"trigger": "repeat entry", "entries": times.split(", ")})


# ---- drone telemetry --------------------------------------------------------
def rule_battery(frame, dets, tracker, cfg):
    tel = frame.telemetry
    if tel.battery_pct < cfg.battery_low_pct and tel.status != "docked":
        yield Candidate("BATTERY_LOW", Severity.MEDIUM,
                        f"Drone battery at {tel.battery_pct:.1f}% - returning to dock, {_hhmm(frame.timestamp)}.",
                        tel.zone, tel.drone_id, {"battery_pct": tel.battery_pct, "threshold_pct": cfg.battery_low_pct})


def rule_altitude(frame, dets, tracker, cfg):
    tel = frame.telemetry
    if tel.altitude_m > cfg.max_altitude_m:
        yield Candidate("ALTITUDE_LIMIT", Severity.MEDIUM,
                        f"Drone altitude {tel.altitude_m:.0f} m exceeds {cfg.max_altitude_m:.0f} m ceiling, "
                        f"{_hhmm(frame.timestamp)}.", tel.zone, tel.drone_id,
                        {"altitude_m": tel.altitude_m, "ceiling_m": cfg.max_altitude_m})


def rule_geofence(frame, dets, tracker, cfg):
    tel = frame.telemetry
    dist = _distance_m(tel.lat, tel.lon, cfg.center_lat, cfg.center_lon)
    if dist > cfg.geofence_radius_m:
        yield Candidate("GEOFENCE_BREACH", Severity.HIGH,
                        f"Drone {dist:.0f} m from property centre (limit {cfg.geofence_radius_m:.0f} m), "
                        f"{_hhmm(frame.timestamp)}.", tel.zone, tel.drone_id,
                        {"distance_m": round(dist), "radius_m": cfg.geofence_radius_m})


DEFAULT_RULES: list[RuleFn] = [
    rule_intrusion, rule_loitering, rule_night_person, rule_restricted_zone,
    rule_unknown_vehicle_night, rule_vehicle_loitering, rule_repeat_vehicle,
    rule_battery, rule_altitude, rule_geofence,
]


class RuleEngine:
    """Runs rules, removes superseded duplicates and applies per-entity cooldown."""

    def __init__(self, cfg: PropertyConfig, rules: list[RuleFn] | None = None):
        self.cfg = cfg
        self.rules = rules or DEFAULT_RULES
        self._last_fired: dict[tuple[str, str], datetime] = {}
        self._seq = 0

    def evaluate(self, frame: Frame, dets: list[Detection], tracker: EntityTracker) -> list[Alert]:
        cands = [c for rule in self.rules for c in rule(frame, dets, tracker, self.cfg)]
        # drop generic alerts superseded by a specific one for the same entity
        # (also when the specific alert fired recently for that entity, e.g. LOITERING at 00:01
        #  hides NIGHT_PERSON for the same person at 00:03)
        cooldown = timedelta(minutes=self.cfg.alert_cooldown_minutes)
        fired = {(c.rule_id, c.entity_id) for c in cands}

        def recently(rule_id: str, entity: str | None) -> bool:
            last = self._last_fired.get((rule_id, entity)) if entity else None
            return last is not None and frame.timestamp - last < cooldown

        kept = [c for c in cands if not any(
            (sup, c.entity_id) in fired or recently(sup, c.entity_id)
            for sup, hidden in SUPERSEDES.items() if c.rule_id in hidden)]
        hidden_by_entity: dict[str | None, list[str]] = {}
        for c in cands:
            if not any(c is k for k in kept):
                hidden_by_entity.setdefault(c.entity_id, []).append(c.rule_id)
        cands = kept
        night = self.cfg.is_night(frame.timestamp.time())
        alerts: list[Alert] = []
        for c in cands:
            key = (c.rule_id, c.entity_id or c.zone)
            last = self._last_fired.get(key)
            if last is not None and frame.timestamp - last < cooldown:
                continue
            self._last_fired[key] = frame.timestamp
            self._seq += 1
            alerts.append(Alert(
                alert_id=f"ALR-{self._seq:04d}", rule_id=c.rule_id, severity=c.severity,
                message=c.message, timestamp=frame.timestamp, frame_id=frame.frame_id,
                zone=c.zone, entity_id=c.entity_id.split("#")[0] if c.entity_id else None,
                recommendation=RECOMMENDATIONS.get(c.rule_id, ""),
                evidence=self._evidence(c, frame, dets, tracker, night, hidden_by_entity.get(c.entity_id, [])),
            ))
        return sorted(alerts, key=lambda a: -a.severity.rank)

    def _evidence(self, c: Candidate, frame: Frame, dets: list[Detection], tracker: EntityTracker,
                  night: bool, superseded: list[str]) -> dict:
        """Everything a reviewer needs to check the decision: rule inputs, the frame, the detection and
        whether the object detector agreed. Pure facts; no model is involved."""
        ent = c.entity_id.split("#")[0] if c.entity_id else None
        det = next((d for d in dets if ent and d.entity_id == ent), None)
        track = tracker.get(ent)
        ev = {"rule_trigger": RULE_TRIGGERS.get(c.rule_id, ""), **c.evidence,
              "night": night, "night_hours": f"{self.cfg.night_start:%H:%M}-{self.cfg.night_end:%H:%M}",
              "frame_id": frame.frame_id, "frame_source": frame.source, "caption": frame.description,
              "drone_zone": frame.telemetry.zone}
        if det is not None:
            ev["detection"] = {"label": det.display_label, "action": det.action, "zone": det.zone,
                               "confidence": det.confidence,
                               **{k: det.attributes[k] for k in ("verified", "detector_count", "source", "clothing",
                                                                 "masked", "no_plates", "lights_off")
                                  if k in det.attributes}}
        if track is not None:
            ev["sightings"] = len(track.sightings)
            ev["first_seen"] = _hhmm(track.first_seen)
        if superseded:
            ev["superseded"] = sorted(set(superseded))  # generic alerts hidden by this more specific one
        return ev
