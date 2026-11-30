"""Learned normality: what usually happens where, and when.

Rules answer "is this dangerous by policy?" (a person at night, a climb). They cannot answer "is this *normal
for this property*?". A pickup truck at the garage at noon breaks no rule, but if no pickup has been there in two
weeks, a guard wants to know. This module learns that from past patrol days.

Model (deliberately simple and explainable, no ML library):
* Every detection is reduced to a key (zone, hour, kind). kind = person | animal | package |
  vehicle:<type> (car, truck, van, suv, scooter, ...).
* For each key we count on how many of the N history days it occurred within +/-1 hour
  (people and cars don't keep exact times). That is the whole model: a table of day counts.
* Surprise is the smoothed share of days with that activity: p = (days_seen + 0.5) / (N + 1).
  It is "unusual" when p < UNUSUAL_P and there are at least MIN_DAYS of history. With 14 days, that means
  seen on at most 1 of 14 days.
* Specific vehicles ("white toyota camry") also carry how many days they were seen at all, so the
  agent can say "regular, seen on 12 of 14 days" or "never seen before".

The baseline never creates or suppresses alerts (rules decide alerts). It adds context to every detection
and alert, and it feeds a separate "unusual activity" stream that people can review.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .config import PropertyConfig
from .models import Detection, Frame
from .perception import CaptionParser

UNUSUAL_P = 0.12  # seen on <= 1 of 14 days
MIN_DAYS = 5      # below this the baseline abstains ("not enough history")
HOUR_WINDOW = 1   # +/- hours that count as "the same time of day"
REGULAR_SHARE = 0.5  # a specific vehicle seen on >= half the days is a regular
# Coarser second check: routine events at a random hour (a dog sometime during the day) are rare in any one
# hour window but common in their part of the day. Unusual needs rarity at BOTH levels.
DAYPARTS = {"night": range(22, 29), "morning": range(5, 12), "afternoon": range(12, 17), "evening": range(17, 22)}


def daypart(hour: int) -> str:
    return next(name for name, hrs in DAYPARTS.items() if hour in hrs or hour + 24 in hrs)
GENERIC_LABELS = {"vehicle", "car", "truck", "van", "suv", "person", "package", "animal"}


def kind_of(d: Detection) -> str:
    if d.object_type == "vehicle":
        return f"vehicle:{d.attributes.get('vehicle_type') or 'vehicle'}"
    return d.object_type


def _kind_text(kind: str) -> str:
    if kind.startswith("vehicle:"):
        t = kind.split(":", 1)[1]
        return "a vehicle" if t == "vehicle" else f"a {t}" if t not in {"suv"} else "an SUV"
    return {"person": "a person", "animal": "an animal", "package": "a package"}.get(kind, kind)


def _is_specific(label: str) -> bool:
    words = label.split()
    return len(words) >= 2 and not all(w in GENERIC_LABELS for w in words) and not label[:1].isdigit()


@dataclass
class ActivityBaseline:
    days: int = 0
    # (zone, hour, kind) -> set of day indices on which it occurred at exactly that hour
    seen: dict[tuple[str, int, str], set[int]] = field(default_factory=lambda: defaultdict(set))
    label_days: dict[str, set[int]] = field(default_factory=lambda: defaultdict(set))
    first_day: str | None = None
    last_day: str | None = None

    # ---- learning -------------------------------------------------------------
    @classmethod
    def learn(cls, cfg: PropertyConfig, days: Iterable[list[Frame]]) -> "ActivityBaseline":
        parser, b = CaptionParser(cfg), cls()
        for i, frames in enumerate(days):
            b.days += 1
            for f in frames:
                day = f.timestamp.date().isoformat()
                b.first_day = min(b.first_day or day, day)
                b.last_day = max(b.last_day or day, day)
                for d in parser.parse(f.description, f.telemetry.zone):
                    b.observe(d, f.timestamp, i)
        return b

    def observe(self, d: Detection, ts: datetime, day_index: int) -> None:
        self.seen[(d.zone, ts.hour, kind_of(d))].add(day_index)
        if d.object_type == "vehicle" and _is_specific(d.label):
            self.label_days[d.label].add(day_index)

    # ---- scoring --------------------------------------------------------------
    def days_seen(self, zone: str, hour: int, kind: str) -> int:
        hit: set[int] = set()
        for dh in range(-HOUR_WINDOW, HOUR_WINDOW + 1):
            hit |= self.seen.get((zone, (hour + dh) % 24, kind), set())
        return len(hit)

    def days_seen_daypart(self, zone: str, hour: int, kind: str) -> int:
        hit: set[int] = set()
        for h in DAYPARTS[daypart(hour)]:
            hit |= self.seen.get((zone, h % 24, kind), set())
        return len(hit)

    def assess(self, d: Detection, ts: datetime, cfg: PropertyConfig | None = None) -> dict[str, Any]:
        kind = kind_of(d)
        zone_txt = cfg.zone_display(d.zone) if cfg else d.zone.replace("_", " ")
        when = f"{(ts.hour - HOUR_WINDOW) % 24:02d}:00-{(ts.hour + HOUR_WINDOW) % 24:02d}:59"
        out: dict[str, Any] = {"kind": kind, "zone": d.zone, "window": when, "days": self.days}
        if self.days < MIN_DAYS:
            out.update(unusual=False, p=None, days_seen=None,
                       summary=f"not enough history yet ({self.days} days; needs {MIN_DAYS})")
            return out
        k = self.days_seen(d.zone, ts.hour, kind)
        kp = self.days_seen_daypart(d.zone, ts.hour, kind)
        p = (k + 0.5) / (self.days + 1)
        p_part = (kp + 0.5) / (self.days + 1)
        part = daypart(ts.hour)
        label_seen = None
        regular = False
        if d.object_type == "vehicle" and _is_specific(d.label):
            label_seen = len(self.label_days.get(d.label, set()))
            regular = label_seen >= REGULAR_SHARE * self.days
        rare_here_now = p < UNUSUAL_P and p_part < UNUSUAL_P
        reasons, notes = [], []
        if label_seen == 0:
            reasons.append(f"this {d.display_label} has never been seen in {self.days} days of history")
        if rare_here_now and not regular:
            reasons.append(f"{_kind_text(kind)} at the {zone_txt} in the {part} was seen on {kp} of {self.days} "
                           f"past days ({k} around {ts:%H}:00)")
        elif rare_here_now and regular:  # a regular at an odd time: worth a note, not an anomaly
            notes.append(f"{d.display_label} is a regular ({label_seen} of {self.days} days) but is not usually "
                         f"at the {zone_txt} in the {part} ({kp} of {self.days} past days)")
        if reasons and d.object_type in {"animal", "package"}:  # statistically rare, but not a security event
            notes, reasons = notes + reasons, []
        unusual = bool(reasons)
        if unusual:
            summary = "Unusual: " + "; ".join(reasons) + "."
        elif notes:
            summary = "Off-schedule: " + "; ".join(notes) + "."
        else:
            summary = (f"Typical: {_kind_text(kind)} at the {zone_txt} in the {part} was seen on {kp} of "
                       f"{self.days} past days")
            if regular:
                summary += f"; {d.display_label} is a regular ({label_seen} of {self.days} days)"
            summary += "."
        p_used = max(p, p_part)
        out.update(unusual=unusual, p=round(p_used, 3), score=round(-math.log10(p_used), 2), days_seen=k,
                   days_seen_daypart=kp, daypart=part, label_days=label_seen, regular=regular,
                   reasons=reasons, notes=notes, summary=summary)
        return out

    def assess_frame(self, dets: list[Detection], ts: datetime, cfg: PropertyConfig | None = None
                     ) -> list[dict[str, Any]]:
        """Assess every detection in one frame. People arriving with a regular vehicle in the same frame
        ("Red Honda Civic parked, two people walking toward warehouse") are that vehicle's party: their
        time-of-day rarity becomes a note instead of an anomaly."""
        out = [self.assess(d, ts, cfg) for d in dets]
        escort = next((d for d, a in zip(dets, out) if a.get("regular")), None)
        if escort is not None:
            for d, a in zip(dets, out):
                if d.object_type == "person" and a["unusual"]:
                    note = (f"arrived with {escort.display_label}, a regular vehicle; "
                            + "; ".join(a["reasons"]))
                    a.update(unusual=False, notes=a.get("notes", []) + [note], reasons=[],
                             summary=f"Off-schedule: {note}.")
        return out

    def profile(self, kinds: Iterable[str] | None = None) -> dict[str, Any]:
        """Zone x hour matrix of 'share of days with activity' (for the console heatmap)."""
        zones = sorted({z for z, _, _ in self.seen})
        all_kinds = sorted({k for _, _, k in self.seen})
        want = [k for k in all_kinds if kinds is None or k in kinds or k.split(":")[0] in kinds]
        rows = []
        for z in zones:
            row = []
            for h in range(24):
                days: set[int] = set()
                for k in want:
                    days |= self.seen.get((z, h, k), set())
                row.append(round(len(days) / self.days, 2) if self.days else 0.0)
            rows.append({"zone": z, "hours": row})
        return {"days": self.days, "first_day": self.first_day, "last_day": self.last_day,
                "kinds": want, "rows": rows,
                "regular_vehicles": sorted(((lbl, len(d)) for lbl, d in self.label_days.items()),
                                           key=lambda x: -x[1])}

    # ---- persistence ----------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {"days": self.days, "first_day": self.first_day, "last_day": self.last_day,
                "seen": [[z, h, k, sorted(v)] for (z, h, k), v in self.seen.items()],
                "label_days": {k: sorted(v) for k, v in self.label_days.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ActivityBaseline":
        b = cls(days=data["days"], first_day=data.get("first_day"), last_day=data.get("last_day"))
        for z, h, k, v in data["seen"]:
            b.seen[(z, h, k)] = set(v)
        for k, v in data.get("label_days", {}).items():
            b.label_days[k] = set(v)
        return b

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_dict()), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "ActivityBaseline":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def default_baseline(cfg: PropertyConfig, days: int = 14, seed: int = 11) -> ActivityBaseline:
    """Baseline learned from `days` simulated routine days before the scripted test day."""
    from .simulator import history_days
    return ActivityBaseline.learn(cfg, history_days(cfg, days, seed))
