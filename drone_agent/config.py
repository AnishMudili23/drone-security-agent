"""Property profile + runtime settings.

The property profile (zones, night hours, known vehicles, thresholds) lives in
config/property.json so a site operator can retune the agent without code changes.
Runtime settings (LLM model, paths) come from environment variables / .env.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROPERTY_FILE = ROOT / "config" / "property.json"
RUNTIME_DIR = ROOT / "runtime"

try:  # optional .env support
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except Exception:  # pragma: no cover - dotenv is optional
    pass


def _parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


@dataclass
class Zone:
    key: str
    display: str
    restricted: str  # "never" | "night" | "always"
    aliases: list[str]
    offset: tuple[float, float]
    adjacent: list[str]
    night_parking: bool = False  # parked vehicles here at night are expected (e.g. parking lot)


@dataclass
class PropertyConfig:
    property_name: str
    center_lat: float
    center_lon: float
    geofence_radius_m: float
    max_altitude_m: float
    battery_low_pct: float
    night_start: time
    night_end: time
    loiter_minutes: float
    vehicle_visit_gap_minutes: float
    alert_cooldown_minutes: float
    zones: dict[str, Zone]
    patrol_route: list[str]
    known_vehicles: list[dict] = field(default_factory=list)

    # ---- helpers -------------------------------------------------------
    def is_night(self, t: time) -> bool:
        """Night window may wrap midnight (22:00 -> 05:00)."""
        if self.night_start <= self.night_end:
            return self.night_start <= t < self.night_end
        return t >= self.night_start or t < self.night_end

    def zone_display(self, key: str) -> str:
        z = self.zones.get(key)
        return z.display if z else key.replace("_", " ")

    def is_known_vehicle(self, label: str) -> bool:
        label = label.lower()
        return any(v["label"].lower() == label for v in self.known_vehicles)

    def zone_restricted_now(self, key: str, t: time) -> bool:
        z = self.zones.get(key)
        if not z:
            return False
        return z.restricted == "always" or (z.restricted == "night" and self.is_night(t))

    def zone_coords(self, key: str) -> tuple[float, float]:
        z = self.zones.get(key)
        dlat, dlon = z.offset if z else (0.0, 0.0)
        return self.center_lat + dlat, self.center_lon + dlon

    @classmethod
    def load(cls, path: str | Path | None = None) -> "PropertyConfig":
        data = json.loads(Path(path or DEFAULT_PROPERTY_FILE).read_text(encoding="utf-8"))
        zones = {
            k: Zone(k, v["display"], v.get("restricted", "never"), v.get("aliases", []),
                    tuple(v.get("offset", [0, 0])), v.get("adjacent", []), v.get("night_parking", False))
            for k, v in data["zones"].items()
        }
        return cls(
            property_name=data["property_name"],
            center_lat=data["center"]["lat"],
            center_lon=data["center"]["lon"],
            geofence_radius_m=data["geofence_radius_m"],
            max_altitude_m=data["max_altitude_m"],
            battery_low_pct=data["battery_low_pct"],
            night_start=_parse_hhmm(data["night_hours"]["start"]),
            night_end=_parse_hhmm(data["night_hours"]["end"]),
            loiter_minutes=data["loiter_minutes"],
            vehicle_visit_gap_minutes=data["vehicle_visit_gap_minutes"],
            alert_cooldown_minutes=data["alert_cooldown_minutes"],
            zones=zones,
            patrol_route=data["patrol_route"],
            known_vehicles=data.get("known_vehicles", []),
        )


@dataclass
class Settings:
    """Runtime settings (env-overridable)."""

    llm_model: str = os.getenv("LLM_MODEL", "qwen2.5:7b-instruct")
    vlm_model: str = os.getenv("VLM_MODEL", "qwen2.5vl:3b")
    ollama_url: str = os.getenv("OLLAMA_URL", "http://localhost:11434")
    use_llm: bool = os.getenv("USE_LLM", "1") == "1"
    use_vector_index: bool = os.getenv("USE_VECTOR_INDEX", "1") == "1"
    db_path: Path = Path(os.getenv("DB_PATH", str(RUNTIME_DIR / "frames.db")))
    vector_dir: Path = Path(os.getenv("VECTOR_DIR", str(RUNTIME_DIR / "chroma")))
    # paused incidents (awaiting human approval) survive an API restart; needs langgraph-checkpoint-sqlite
    durable_incidents: bool = os.getenv("DURABLE_INCIDENTS", "1") == "1"
    incident_db: Path = Path(os.getenv("INCIDENT_DB", str(RUNTIME_DIR / "incidents.db")))
    # optional API key: unset = open (local demo); set = every API call needs it (header x-api-key or cookie dsa_key)
    api_key: str = os.getenv("API_KEY", "")
    # data retention: frames/detections/alerts older than this many days are pruned (0 = keep everything)
    retention_days: int = int(os.getenv("RETENTION_DAYS", "0"))
    # hosted demo (no GPU): video jobs replay model outputs recorded on the dev laptop (perception/replay.py)
    # through the real pipeline; uploads are off. Never the default.
    demo_replay: bool = os.getenv("DEMO_REPLAY", "0") == "1"
    # learned normality: per-zone/hour activity profile from past days (context only; never decides alerts)
    use_baseline: bool = os.getenv("USE_BASELINE", "1") == "1"
    baseline_days: int = int(os.getenv("BASELINE_DAYS", "14"))


settings = Settings()
