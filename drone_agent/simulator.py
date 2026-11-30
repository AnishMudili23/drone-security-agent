"""Simulated drone feed: telemetry + text frame descriptions.

`build_day_scenario()` produces a deterministic 24 h patrol of the property:
routine patrol frames every 10 minutes plus a scripted storyline of security
events (midnight loiterer, fence intrusion, deliveries, a blue Ford F150 that
enters twice, an unplated SUV at night, a low-battery return-to-dock, an
altitude excursion). Battery drain / recharge is simulated so telemetry rules
and coverage gaps are realistic.

`random_frames()` generates arbitrarily long randomised feeds for the
scalability benchmark.
"""
from __future__ import annotations

import json
import math
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

from .config import PropertyConfig
from .models import Frame, Telemetry

DAY = date(2026, 11, 25)
DRAIN_PER_MIN = 0.12  # % battery per minute of flight
RECHARGE_MINUTES = 40
START_BATTERY = 85.0

# (HH:MM, zone, description)
STORYLINE: list[tuple[str, str, str]] = [
    ("00:01", "main_gate", "Person in dark hoodie loitering near main gate"),
    ("00:03", "main_gate", "Person in dark hoodie standing at main gate, looking at the keypad"),
    ("00:05", "main_gate", "Person in dark hoodie still standing near main gate"),
    ("00:07", "main_gate", "Person in dark hoodie walking away from main gate toward the street"),
    ("02:30", "perimeter_fence", "Person climbing perimeter fence near the backyard"),
    ("02:31", "backyard", "Person crouching near backyard shed"),
    ("02:33", "backyard", "Person running from backyard shed toward perimeter fence"),
    ("06:45", "main_gate", "White Toyota Camry exiting through main gate"),
    ("08:15", "main_gate", "White delivery van stopped at main gate; courier carrying package"),
    ("08:17", "front_door", "Courier left package at front door"),
    ("08:19", "main_gate", "White delivery van exiting through main gate"),
    ("10:10", "backyard", "Dog crossing backyard lawn"),
    ("11:58", "main_gate", "Blue Ford F150 pickup truck entering through main gate"),
    ("12:00", "garage", "Blue Ford F150 parked at garage"),
    ("13:10", "main_gate", "Blue Ford F150 exiting through main gate"),
    ("14:20", "parking_lot", "Red Honda Civic parked in parking lot, two people walking toward warehouse"),
    ("14:25", "warehouse", "Two people standing at warehouse door"),
    ("18:30", "main_gate", "Blue Ford F150 entering through main gate"),
    ("18:32", "garage", "Blue Ford F150 parked at garage"),
    ("19:05", "main_gate", "White Toyota Camry entering through main gate"),
    ("19:07", "garage", "White Toyota Camry parked at garage"),
    ("22:40", "main_gate", "Black SUV with no visible plates idling at main gate, headlights off"),
    ("22:44", "main_gate", "Black SUV still idling at main gate"),
    ("22:47", "main_gate", "Black SUV leaving main gate"),
    ("23:50", "perimeter_fence", "Deer grazing near perimeter fence"),
]
ALTITUDE_SPIKES = {"17:10": 126.0}  # wind gust pushes drone above ceiling

PATROL_TEXT = {
    "main_gate": "Main gate closed, no activity",
    "driveway": "Driveway empty",
    "front_door": "Front door closed, porch clear",
    "garage": "Garage door closed, no vehicles outside",
    "parking_lot": "Parking lot quiet, no movement",
    "warehouse": "Warehouse loading bay shut, no movement",
    "backyard": "Backyard clear",
    "perimeter_fence": "Perimeter fence intact, no activity",
}
BASE_ALTITUDE = {"main_gate": 40, "driveway": 45, "front_door": 35, "garage": 45, "parking_lot": 60,
                 "warehouse": 70, "backyard": 50, "perimeter_fence": 55, "dock": 0}


def _at(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(DAY.year, DAY.month, DAY.day, h, m)


def _telemetry(cfg: PropertyConfig, ts: datetime, zone: str, battery: float, idx: int,
               status: str, altitude: float | None = None) -> Telemetry:
    lat, lon = cfg.zone_coords(zone)
    jitter = 0.00001 * math.sin(idx * 1.7)
    return Telemetry(timestamp=ts, lat=round(lat + jitter, 6), lon=round(lon - jitter, 6),
                     altitude_m=altitude if altitude is not None else BASE_ALTITUDE.get(zone, 50) + (idx % 3),
                     battery_pct=round(battery, 1), heading_deg=float((idx * 37) % 360), zone=zone,
                     status=status)


def build_day_scenario(cfg: PropertyConfig) -> list[Frame]:
    events = {_at(t): (z, d) for t, z, d in STORYLINE}
    event_times = sorted(events)
    slots: list[datetime] = sorted(set(event_times) | {
        _at("00:00") + timedelta(minutes=10 * i) for i in range(144)
        if not any(abs((_at("00:00") + timedelta(minutes=10 * i) - e).total_seconds()) <= 120 for e in event_times)
    })
    frames: list[Frame] = []
    battery, last_ts, docked_until, route_i = START_BATTERY, slots[0], None, 0
    for ts in slots:
        if docked_until and ts < docked_until:
            if ts in events:
                raise ValueError(f"storyline event at {ts:%H:%M} falls in a docking window")
            continue
        if docked_until and ts >= docked_until:
            battery, docked_until, last_ts = 100.0, None, ts
        battery -= DRAIN_PER_MIN * (ts - last_ts).total_seconds() / 60
        last_ts = ts
        idx = len(frames) + 1
        if ts in events:
            zone, desc = events[ts]
            status = "investigating"
        else:
            zone = cfg.patrol_route[route_i % len(cfg.patrol_route)]
            route_i += 1
            desc, status = PATROL_TEXT[zone], "patrol"
        alt = ALTITUDE_SPIKES.get(f"{ts:%H:%M}")
        if battery < cfg.battery_low_pct:
            status = "returning"
            desc = f"{desc}. Drone returning to dock (low battery)"
            docked_until = ts + timedelta(minutes=RECHARGE_MINUTES)
        frames.append(Frame(idx, ts, f"Frame {idx}: {desc}", _telemetry(cfg, ts, zone, battery, idx, status, alt)))
    return frames


# ---- randomised feed for scale tests ----------------------------------------
_R_VEH = ["white toyota camry", "blue ford f150", "red honda civic", "black suv", "white delivery van",
          "silver hyundai creta", "grey tata nexon"]
_R_ACT_V = ["entering through", "parked at", "exiting through", "idling at"]
_R_ACT_P = ["walking near", "standing at", "loitering near", "running across", "climbing"]


def random_frames(cfg: PropertyConfig, n: int, seed: int = 7, start: datetime | None = None,
                  step_seconds: int = 30, activity: float = 0.3) -> Iterator[Frame]:
    rng = random.Random(seed)
    ts = start or _at("00:00")
    zones = [z for z in cfg.patrol_route]
    battery = 100.0
    for i in range(1, n + 1):
        zone = rng.choice(zones)
        zname = cfg.zone_display(zone)
        r = rng.random()
        if r < activity * 0.5:
            desc = f"{rng.choice(_R_VEH).title()} {rng.choice(_R_ACT_V)} {zname}"
        elif r < activity:
            act = rng.choice(_R_ACT_P)
            desc = f"Person {act} {zname}" if act != "climbing" else f"Person climbing {zname}"
        else:
            desc = PATROL_TEXT[zone]
        battery = battery - 0.05 if battery > 25 else 100.0
        yield Frame(i, ts, f"Frame {i}: {desc}", _telemetry(cfg, ts, zone, battery, i, "patrol"))
        ts += timedelta(seconds=step_seconds)


# ---- routine history (for the learned-normality baseline) ----------------------
# What an ordinary day at this property looks like. Each entry: probability that it happens on a weekday /
# weekend day, the time window it happens in, and the frames it produces (minute offset, zone, caption).
# Deliberately NOT in the routine: anyone at night, anyone at the fence, unknown pickups or SUVs, people in
# the backyard. The scripted test day (STORYLINE) contains both routine events and anomalies.
ROUTINE: list[tuple[float, float, str, str, list[tuple[int, str, str]]]] = [
    (0.95, 0.40, "06:30", "07:15", [(0, "main_gate", "White Toyota Camry exiting through main gate")]),
    (0.95, 0.60, "18:20", "19:50", [(0, "main_gate", "White Toyota Camry entering through main gate"),
                                    (2, "garage", "White Toyota Camry parked at garage")]),
    (0.95, 0.30, "08:40", "09:30", [(0, "main_gate", "Grey Honda Activa scooter entering through main gate"),
                                    (3, "front_door", "Housekeeper walking to front door")]),
    (0.95, 0.30, "16:30", "17:30", [(0, "main_gate", "Grey Honda Activa scooter exiting through main gate")]),
    (0.60, 0.25, "08:00", "11:30", [(0, "main_gate", "White delivery van stopped at main gate; courier carrying package"),
                                    (2, "front_door", "Courier left package at front door"),
                                    (4, "main_gate", "White delivery van exiting through main gate")]),
    (0.90, 0.10, "09:00", "09:40", [(0, "main_gate", "Red Honda Civic entering through main gate"),
                                    (3, "parking_lot", "Red Honda Civic parked in parking lot, two people walking toward warehouse")]),
    (0.85, 0.05, "10:00", "16:00", [(0, "warehouse", "Two people standing at warehouse door")]),
    (0.70, 0.05, "11:00", "15:30", [(0, "warehouse", "Person carrying boxes at warehouse loading bay")]),
    (0.90, 0.10, "17:00", "18:00", [(0, "main_gate", "Red Honda Civic exiting through main gate")]),
    (0.80, 0.90, "07:00", "19:00", [(0, "backyard", "Dog crossing backyard lawn")]),
    (0.40, 0.40, "08:00", "18:00", [(0, "driveway", "Person walking on driveway")]),
    (0.30, 0.30, "21:00", "23:59", [(0, "perimeter_fence", "Deer grazing near perimeter fence")]),
]


def normal_day(cfg: PropertyConfig, day: date, rng: random.Random) -> list[Frame]:
    """One routine day: only the frames where something happens (empty patrol frames carry no detections,
    so they add nothing to the activity profile)."""
    weekday = day.weekday() < 5
    events: list[tuple[datetime, str, str]] = []
    for p_week, p_weekend, start, end, frames in ROUTINE:
        if rng.random() >= (p_week if weekday else p_weekend):
            continue
        (h1, m1), (h2, m2) = map(int, start.split(":")), map(int, end.split(":"))
        t0 = datetime(day.year, day.month, day.day, h1, m1)
        span = int((datetime(day.year, day.month, day.day, h2, m2) - t0).total_seconds() // 60)
        t = t0 + timedelta(minutes=rng.randint(0, max(0, span)))
        events += [(t + timedelta(minutes=off), zone, desc) for off, zone, desc in frames]
    out = []
    for i, (ts, zone, desc) in enumerate(sorted(events), start=1):
        out.append(Frame(i, ts, f"Frame {i}: {desc}", _telemetry(cfg, ts, zone, 80.0, i, "patrol")))
    return out


def history_days(cfg: PropertyConfig, n: int = 14, seed: int = 11, end: date | None = None) -> list[list[Frame]]:
    """`n` routine days ending the day before `end` (default: the scripted test day)."""
    rng = random.Random(seed)
    end = end or DAY
    return [normal_day(cfg, end - timedelta(days=n - i), rng) for i in range(n)]


# ---- persistence --------------------------------------------------------------
def save_frames(frames: list[Frame], path: str | Path) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps([f.to_dict() for f in frames], indent=1), encoding="utf-8")


def load_frames(path: str | Path) -> list[Frame]:
    return [Frame.from_dict(d) for d in json.loads(Path(path).read_text(encoding="utf-8"))]
