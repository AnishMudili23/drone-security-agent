"""Core data types that flow through the pipeline."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return ["info", "low", "medium", "high", "critical"].index(self.value)


@dataclass
class Telemetry:
    timestamp: datetime
    lat: float
    lon: float
    altitude_m: float
    battery_pct: float
    heading_deg: float
    zone: str
    status: str = "patrol"  # patrol | returning | docked | investigating
    drone_id: str = "dock-01"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Telemetry":
        d = dict(d)
        d["timestamp"] = datetime.fromisoformat(d["timestamp"])
        return cls(**d)


@dataclass
class Frame:
    frame_id: int
    timestamp: datetime
    description: str  # caption: simulated text or VLM output
    telemetry: Telemetry
    image_path: str | None = None
    source: str = "simulated"  # simulated | vlm
    visual: dict | None = None  # object-detector output (boxes, counts, appearance) for real frames

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "timestamp": self.timestamp.isoformat(),
            "description": self.description,
            "telemetry": self.telemetry.to_dict(),
            "image_path": self.image_path,
            "source": self.source,
            **({"visual": {k: v for k, v in self.visual.items() if k != "objects"}} if self.visual else {}),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Frame":
        return cls(
            frame_id=d["frame_id"],
            timestamp=datetime.fromisoformat(d["timestamp"]),
            description=d["description"],
            telemetry=Telemetry.from_dict(d["telemetry"]),
            image_path=d.get("image_path"),
            source=d.get("source", "simulated"),
        )


@dataclass
class Detection:
    object_type: str  # person | vehicle | animal | package
    label: str  # normalised lower-case label, e.g. "blue ford f150"
    zone: str
    action: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    count: int = 1
    confidence: float = 1.0
    entity_id: str | None = None

    @property
    def display_label(self) -> str:
        if self.object_type == "person":
            role = self.attributes.get("role")
            base = (role.capitalize() if role else "Person") if self.count == 1 else f"{self.count} people"
            clothing = self.attributes.get("clothing")
            return f"{base} in {clothing}" if clothing else base
        words = []
        for w in self.label.split():
            upper = any(c.isdigit() for c in w) or w in {"suv", "bmw"}
            words.append(w.upper() if upper else w.capitalize())
        label = " ".join(words)
        if self.count > 1:
            colors = self.attributes.get("colors")
            prefix = "/".join(colors) + " " if colors else ""
            label = f"{self.count} {prefix}{label}s"
            label = label[0].upper() + label[1:]
            label = " ".join(w if w.isupper() or w.rstrip("s").isupper() else w.lower()
                             for w in label.split())
        return label


@dataclass
class Alert:
    alert_id: str
    rule_id: str
    severity: Severity
    message: str
    timestamp: datetime
    frame_id: int
    zone: str
    entity_id: str | None = None
    recommendation: str = ""
    analyst_note: str = ""  # optional LLM review
    evidence: dict[str, Any] = field(default_factory=dict)  # rule inputs + frame/detection facts (explainability)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class FrameResult:
    frame: Frame
    detections: list[Detection]
    logs: list[str]
    alerts: list[Alert]
    anomalies: list[dict] = field(default_factory=list)  # learned-normality findings (never alerts)
