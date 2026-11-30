"""Simulated drone control API (stand-in for a real dock/flight API).

The agent never talks to "the drone" directly; it calls this API, exactly as it
would call a real fleet-management service. The simulator enforces the same
kind of preconditions a real flight stack does, so the agents must reason about
operational constraints, not just security context:

* flight commands need battery >= `min_battery_for_flight` and a live link
* targets must be inside the geofence (known property zones)
* altitude is clamped to the legal ceiling
* commands can fail (link loss injection) -> callers must handle errors

Every call is appended to an audit log (who asked, what, result).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import PropertyConfig

FLIGHT_COMMANDS = {"fly_to", "hover", "orbit", "spotlight_on", "record", "descend"}
GROUND_COMMANDS = {"notify", "return_to_dock", "log"}
# battery cost (%) per command, rough flight-time model
COST = {"fly_to": 3.0, "hover": 2.0, "orbit": 4.0, "spotlight_on": 1.0, "record": 0.5, "descend": 0.5,
        "return_to_dock": 1.0, "notify": 0.0, "log": 0.0}


class DroneAPIError(RuntimeError):
    pass


@dataclass
class DroneState:
    drone_id: str = "dock-01"
    zone: str = "dock"
    battery_pct: float = 100.0
    altitude_m: float = 0.0
    status: str = "docked"  # docked | patrol | investigating | returning
    link_ok: bool = True
    spotlight: bool = False
    recording: bool = False


@dataclass
class DroneControlAPI:
    cfg: PropertyConfig
    state: DroneState = field(default_factory=DroneState)
    min_battery_for_flight: float = 30.0
    fail_next: int = 0  # inject N transient link failures (tests / demo)
    audit: list[dict[str, Any]] = field(default_factory=list)

    # ---- queries ------------------------------------------------------------------
    def get_status(self) -> dict[str, Any]:
        s = self.state
        return {"drone_id": s.drone_id, "zone": s.zone, "battery_pct": round(s.battery_pct, 1),
                "altitude_m": s.altitude_m, "status": s.status, "link_ok": s.link_ok,
                "spotlight": s.spotlight, "recording": s.recording,
                "flight_ready": s.link_ok and s.battery_pct >= self.min_battery_for_flight,
                "est_flight_minutes": max(0, round((s.battery_pct - 20) / 0.12))}  # 0.12 %/min drain

    def sync_from_telemetry(self, tel) -> None:
        """Mirror the latest telemetry frame into the simulated drone."""
        self.state.zone, self.state.battery_pct = tel.zone, tel.battery_pct
        self.state.altitude_m, self.state.status = tel.altitude_m, tel.status

    # ---- commands -----------------------------------------------------------------
    def execute(self, command: str, params: dict | None = None, requested_by: str = "agent") -> dict[str, Any]:
        params = params or {}
        entry = {"ts": datetime.now().isoformat(timespec="seconds"), "command": command, "params": params,
                 "requested_by": requested_by}
        try:
            result = self._execute(command, params)
            entry.update(ok=True, result=result)
            return {"ok": True, **result}
        except DroneAPIError as e:
            entry.update(ok=False, error=str(e))
            return {"ok": False, "error": str(e)}
        finally:
            self.audit.append(entry)

    def _execute(self, command: str, params: dict) -> dict[str, Any]:
        s = self.state
        if command not in FLIGHT_COMMANDS | GROUND_COMMANDS:
            raise DroneAPIError(f"unknown command {command!r}")
        if command in GROUND_COMMANDS and command != "return_to_dock":
            return {"detail": f"{command}: {params.get('message', '')}".strip()}
        if self.fail_next > 0:
            self.fail_next -= 1
            raise DroneAPIError("telemetry link timeout")
        if not s.link_ok:
            raise DroneAPIError("no link to drone")
        if command == "return_to_dock":
            s.zone, s.altitude_m, s.status, s.spotlight, s.recording = "dock", 0.0, "docked", False, False
            return {"detail": "returned to dock"}
        if s.battery_pct - COST[command] < self.min_battery_for_flight - 5:
            raise DroneAPIError(f"battery {s.battery_pct:.0f}% too low for {command}")
        target = params.get("zone", s.zone)
        if target not in self.cfg.zones:
            raise DroneAPIError(f"zone {target!r} outside geofence")
        if command == "fly_to":
            s.zone, s.status = target, "investigating"
            s.altitude_m = min(float(params.get("altitude_m", 40)), self.cfg.max_altitude_m)
        elif command == "hover":
            s.altitude_m = min(float(params.get("altitude_m", 25)), self.cfg.max_altitude_m)
        elif command == "descend":
            s.altitude_m = max(15.0, s.altitude_m - 10)
        elif command == "spotlight_on":
            s.spotlight = True
        elif command == "record":
            s.recording = True
        s.battery_pct -= COST[command]
        return {"detail": f"{command} ok", "zone": s.zone, "altitude_m": s.altitude_m,
                "battery_pct": round(s.battery_pct, 1)}
