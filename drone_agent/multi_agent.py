"""Multi-agent incident response (LangGraph, supervisor pattern).

When the rule engine raises a HIGH/CRITICAL alert, an *incident* is handed to a
team of specialised agents coordinated by a supervisor:

                               ┌──────────────┐
                ┌────────────▶ │  SUPERVISOR  │ ◀──────────────┐   routes on shared state
                │              └──────┬───────┘                │
     ┌──────────┴──────────┐          │ (one step at a time after the parallel gather)
     │ parallel gather     │          ▼
     │  Perception  (what is seen, how sure)      Security Analyst (threat level)
     │  Tracking    (who is it, seen before?)  ─▶ Safety: capability ─▶ Response: plan
     │  Telemetry   (where was / is the drone)    ─▶ Safety: plan check ─▶ Human approval (interrupt)
     └─────────────────────┘                      ─▶ Safety: pre-flight re-check ─▶ Executor (Drone API)

Why separate agents? Each has a different information source and failure mode:
perception reasons about evidence quality, tracking about history, telemetry about
where the drone was when it saw this and how far it is now, the analyst about threat,
safety about the *drone*, response about actions. Perception, tracking and telemetry
read independent sources, so they run in parallel (one LangGraph super-step).

Safety checks three times, because each check answers a different question:
1. capability - can the drone fly at all? (link, battery, target inside geofence)
2. plan check - is *this* plan safe? (battery for every step plus the return, altitudes under
   the ceiling, every target inside the geofence). Humans are only asked to approve plans
   that passed it.
3. pre-flight - is it still safe *now*? Approval can arrive hours later (approvals are durable
   and survive restarts), so the drone is re-checked right before any flight command.
A failed check makes the Response agent re-plan a ground response (guard + notify). That
disagreement between the analyst ("respond") and safety ("not with the drone") is the
point of having more than one agent.

Agent-to-agent communication = the typed `IncidentState` (structured outputs each
agent writes) + an append-only `messages` log (who told whom what), which is also
the human-readable trace.

Decisions are deterministic by default (auditable, testable, work offline); if
an LLM is supplied the Security Analyst adds a narrative assessment. The LLM
never changes the route or issues commands.
"""
from __future__ import annotations

import operator
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any, Callable, TypedDict

from .drone_api import COST, FLIGHT_COMMANDS, DroneControlAPI
from .models import Alert, FrameResult, Severity
from .pipeline import SecurityPipeline
from .rules import _distance_m

LEVELS = ["info", "low", "medium", "high", "critical"]
CRUISE_SPEED_MS = 8.0  # simulated drone cruise speed, for the ETA estimate
PARALLEL_GATHER = ("perception", "tracking", "telemetry")

# Response playbook: rule -> drone actions (only used when Safety says the drone can fly)
PLAYBOOK: dict[str, list[tuple[str, dict]]] = {
    "INTRUSION": [("fly_to", {}), ("hover", {"altitude_m": 25}), ("spotlight_on", {}), ("record", {})],
    "LOITERING": [("fly_to", {}), ("hover", {"altitude_m": 30}), ("spotlight_on", {})],
    "NIGHT_PERSON": [("fly_to", {}), ("record", {})],
    "RESTRICTED_ZONE": [("fly_to", {}), ("record", {})],
    "UNKNOWN_VEHICLE_NIGHT": [("fly_to", {}), ("descend", {}), ("record", {})],
    "VEHICLE_LOITERING": [("fly_to", {}), ("orbit", {}), ("record", {})],
}


class IncidentState(TypedDict, total=False):
    incident_id: str
    alert: dict
    frame: dict
    detections: list[dict]
    perception: dict
    history: dict
    telemetry: dict
    assessment: dict
    safety: dict
    plan_check: dict
    plan: dict
    approval: dict
    preflight: dict
    execution: list[dict]
    outcome: str
    route: Any  # str, or a list of nodes to run in parallel
    messages: Annotated[list[dict], operator.add]  # agent-to-agent log (reducer: append)


def _msg(frm: str, to: str, content: str) -> list[dict]:
    # wall-clock time of the agent's step (execution timeline in the UI), not the video time
    return [{"from": frm, "to": to, "content": content, "ts": datetime.now().isoformat(timespec="milliseconds")}]


def _flight(plan: dict | None) -> list[dict]:
    return [x for x in (plan or {}).get("actions", []) if x["command"] in FLIGHT_COMMANDS]


class IncidentResponder:
    """Builds and runs the LangGraph incident workflow for one property."""

    def __init__(self, pipeline: SecurityPipeline, drone: DroneControlAPI, llm=None,
                 approver: Callable[[IncidentState], dict] | None = None, checkpointer=None):
        self.p = pipeline
        self.checkpointer = checkpointer  # None -> in-memory (lost on restart); see sqlite_checkpointer()
        self.drone = drone
        self.llm = llm
        self.approver = approver  # None -> LangGraph interrupt (wait for a human)
        self.graph = self._build()

    # ------------------------------------------------------------------ gather (parallel)
    def perception_agent(self, s: IncidentState) -> dict:
        a, dets = s["alert"], s.get("detections", [])
        subject = [d for d in dets if d.get("entity_id") == a.get("entity_id")] or dets
        track = self.p.tracker.get(a.get("entity_id"))
        n = len(track.sightings) if track else 0
        source = s["frame"].get("source", "simulated")
        verified = [d.get("verified") for d in subject if d.get("verified") is not None]
        if source == "simulated":
            confidence, why = "high", "ground-truth simulated caption"
        elif verified and all(verified):
            confidence, why = "high", "VLM and object detector agree"
        elif verified and not any(verified) and n < 3:
            confidence, why = "low", "object detector did not see it (possible VLM hallucination)"
        elif n >= 3:
            confidence, why = "high", f"seen in {n} VLM frames"
        elif n == 2:
            confidence, why = "medium", "seen in 2 VLM frames"
        else:
            confidence, why = "low", "single VLM frame (possible hallucination)"
        obs = "; ".join(f"{d['display']} {d.get('action') or 'seen'} at {self.p.cfg.zone_display(d['zone'])}"
                        for d in subject) or s["frame"]["description"]
        out = {"observation": obs, "confidence": confidence, "evidence": why, "frame_id": s["frame"]["frame_id"]}
        return {"perception": out,
                "messages": _msg("perception", "supervisor", f"Observed: {obs} (confidence {confidence}: {why}).")}

    def tracking_agent(self, s: IncidentState) -> dict:
        a = s["alert"]
        ts = s["frame"]["ts_dt"]
        track = self.p.tracker.get(a.get("entity_id"))
        alerts = self.p.index.alerts()
        prior = [r for r in alerts if r["entity_id"] and r["entity_id"] == a.get("entity_id")
                 and r["alert_id"] != a["alert_id"]]
        window = (ts - timedelta(minutes=60)).isoformat()
        nearby = [r for r in alerts if r["zone"] == a["zone"] and window <= r["ts"] < ts.isoformat()
                  and r["alert_id"] != a["alert_id"]]
        zone_minutes: dict[str, float] = {}
        if track:  # time spent per zone, from consecutive sightings
            for (t0, z0, _), (t1, _z1, _a1) in zip(track.sightings, track.sightings[1:]):
                zone_minutes[z0] = zone_minutes.get(z0, 0.0) + (t1 - t0).total_seconds() / 60
        hist = {
            "entity_id": a.get("entity_id"),
            "sightings": len(track.sightings) if track else 0,
            "first_seen": track.first_seen.strftime("%H:%M") if track else None,
            "dwell_min": round(track.dwell_minutes, 1) if track else 0,
            "zone_minutes": {k: round(v, 1) for k, v in zone_minutes.items()},
            "entries_today": [e.strftime("%H:%M") for e in track.entries] if track else [],
            "prior_alerts_same_entity": [f"{r['ts'][11:16]} {r['rule_id']}" for r in prior],
            "recent_alerts_same_zone": [f"{r['ts'][11:16]} {r['rule_id']}" for r in nearby],
        }
        hist["repeat_offender"] = bool(hist["prior_alerts_same_entity"]) or len(hist["entries_today"]) >= 2
        # soft re-ID link (never merged; informs the human, does not change the threat level)
        hist["possible_match"] = track.possible_match if track else None
        summary = (f"{a.get('entity_id') or 'subject'}: {hist['sightings']} sightings since {hist['first_seen']}, "
                   f"{len(prior)} prior alert(s), {len(nearby)} other alert(s) in this zone in the last hour.")
        if hist["possible_match"]:
            pm = hist["possible_match"]
            summary += f" Possibly the same person as {pm['entity_id']} ({pm['reason']}); not merged."
        return {"history": hist, "messages": _msg("tracking", "supervisor", summary)}

    def telemetry_agent(self, s: IncidentState) -> dict:
        """Correlate the drone with the incident: where it was when it captured the frame (direct view or
        not), where it is now, how far and how long to get there, and what the trip costs in battery."""
        cfg, tel = self.p.cfg, s["frame"].get("telemetry") or {}
        target = s["alert"]["zone"]
        cap_zone = tel.get("zone", s["frame"].get("zone"))
        zcfg = cfg.zones.get(target)
        direct = cap_zone == target or (zcfg is not None and cap_zone in zcfg.adjacent)
        now = self.drone.get_status()
        (lat1, lon1), (lat2, lon2) = cfg.zone_coords(now["zone"]), cfg.zone_coords(target)
        dist = _distance_m(lat1, lon1, lat2, lon2)
        out = {"captured_from": cap_zone, "capture_altitude_m": tel.get("altitude_m"),
               "capture_battery_pct": tel.get("battery_pct"), "direct_view": direct,
               "drone_zone_now": now["zone"], "drone_status_now": now["status"],
               "distance_m": round(dist), "eta_s": round(dist / CRUISE_SPEED_MS),
               "coverage_gap": now["status"] in {"docked", "returning"} and now["zone"] != target}
        text = (f"Frame captured from {cfg.zone_display(cap_zone)} at {tel.get('altitude_m', '?')} m "
                f"({'direct view' if direct else 'NOT a direct view of the alert zone'}). Drone now "
                f"{now['status']} at {now['zone']}, {out['distance_m']} m away, ETA ~{out['eta_s']} s.")
        return {"telemetry": out, "messages": _msg("telemetry", "supervisor", text)}

    # ------------------------------------------------------------------ assess / plan
    def security_analyst_agent(self, s: IncidentState) -> dict:
        a, per, hist = s["alert"], s["perception"], s["history"]
        tel = s.get("telemetry", {})
        level = LEVELS.index(a["severity"])
        reasons = [f"rule {a['rule_id']} ({a['severity']})"]
        if hist["repeat_offender"]:
            level = min(level + 1, 4)
            reasons.append("repeat entity / prior alerts -> escalate")
        if len(hist["recent_alerts_same_zone"]) >= 2:
            level = min(level + 1, 4)
            reasons.append("cluster of alerts in zone -> escalate")
        if per["confidence"] == "low" and level < 4:  # never de-escalate a CRITICAL
            level = max(level - 1, 0)
            reasons.append("low perception confidence -> de-escalate")
        if tel and not tel.get("direct_view", True):
            reasons.append("drone was not looking at the alert zone directly (location inferred)")
        threat = LEVELS[level]
        needs_response = level >= 3
        narrative = f"Threat {threat.upper()}: {a['message']} " + ("; ".join(reasons[1:]) if len(reasons) > 1 else "")
        if self.llm is not None:
            try:
                narrative = self.llm.invoke(
                    "You are a security analyst. In ONE sentence assess this drone security incident for the "
                    f"owner. Facts: alert={a['message']}; observation={per['observation']}; "
                    f"history={hist}; computed threat level={threat}.").content.strip()
            except Exception:
                pass  # deterministic narrative stays
        out = {"threat_level": threat, "needs_response": needs_response, "reasons": reasons, "narrative": narrative}
        return {"assessment": out,
                "messages": _msg("security_analyst", "supervisor",
                                 f"Threat {threat}; {'response needed' if needs_response else 'log only'}. "
                                 f"Reasons: {', '.join(reasons)}.")}

    # ------------------------------------------------------------------ safety (3 checkpoints)
    def _capability(self, st: dict, target: str) -> list[str]:
        blockers = []
        if not st["link_ok"]:
            blockers.append("no telemetry link")
        if st["battery_pct"] < self.drone.min_battery_for_flight:
            blockers.append(f"battery {st['battery_pct']:.0f}% < {self.drone.min_battery_for_flight:.0f}% flight minimum")
        if target not in self.p.cfg.zones:
            blockers.append(f"target {target} outside geofence")
        return blockers

    def _plan_problems(self, plan: dict, st: dict) -> tuple[list[str], float]:
        """Whole-plan check: battery for every flight step plus the return, altitude ceiling, geofence."""
        flight = _flight(plan)
        need = sum(COST[x["command"]] for x in flight) + COST["return_to_dock"]
        reserve = self.drone.min_battery_for_flight - 5  # the drone API refuses commands below this
        problems = []
        if st["battery_pct"] - need < reserve:
            problems.append(f"plan needs ~{need:.1f}% battery incl. return; {st['battery_pct']:.0f}% available "
                            f"leaves less than the {reserve:.0f}% reserve")
        for x in flight:
            alt = x["params"].get("altitude_m")
            if alt is not None and alt > self.p.cfg.max_altitude_m:
                problems.append(f"{x['command']} at {alt} m exceeds the {self.p.cfg.max_altitude_m:.0f} m ceiling")
            if x["params"].get("zone") not in self.p.cfg.zones:
                problems.append(f"{x['command']} target {x['params'].get('zone')} outside geofence")
        return problems, need

    def safety_agent(self, s: IncidentState) -> dict:
        st = self.drone.get_status()
        target = s["alert"]["zone"]
        if "safety" not in s:  # 1. capability
            blockers = self._capability(st, target)
            out = {"flight_allowed": not blockers, "blockers": blockers, "drone": st,
                   "max_altitude_m": self.p.cfg.max_altitude_m}
            text = ("Drone can respond: " if not blockers else "VETO flight: ") + \
                   (", ".join(blockers) if blockers else f"battery {st['battery_pct']:.0f}%, "
                                                          f"~{st['est_flight_minutes']} min flight time, link ok.")
            return {"safety": out, "messages": _msg("safety", "supervisor", text)}
        if "plan_check" not in s:  # 2. plan check, before a human is asked
            problems, need = self._plan_problems(s["plan"], st)
            out = {"ok": not problems, "problems": problems, "battery_needed_pct": round(need, 1)}
            text = (f"Plan check passed: needs ~{need:.1f}% battery incl. return, altitudes under ceiling, "
                    "targets inside geofence." if not problems else "VETO plan: " + "; ".join(problems))
            return {"plan_check": out, "messages": _msg("safety", "supervisor", text)}
        # 3. pre-flight re-check right before execution (state may have changed while waiting for approval)
        problems = self._capability(st, target) + self._plan_problems(s["plan"], st)[0]
        out = {"ok": not problems, "problems": problems, "drone": st}
        text = (f"Pre-flight check passed: link ok, battery {st['battery_pct']:.0f}%, plan still fits." if not problems
                else "VETO at pre-flight (state changed since approval): " + "; ".join(problems))
        return {"preflight": out, "messages": _msg("safety", "supervisor", text)}

    def response_agent(self, s: IncidentState) -> dict:
        a, safety = s["alert"], s["safety"]
        vetoes = list(safety["blockers"])
        if s.get("plan_check") and not s["plan_check"]["ok"]:
            vetoes += s["plan_check"]["problems"]
        if s.get("preflight") and not s["preflight"]["ok"]:
            vetoes += s["preflight"]["problems"]
        actions: list[dict] = []
        if not vetoes:
            for cmd, params in PLAYBOOK.get(a["rule_id"], [("fly_to", {}), ("record", {})]):
                actions.append({"command": cmd, "params": {"zone": a["zone"], **params}})
        else:
            actions.append({"command": "notify", "params": {
                "message": f"Drone unavailable ({'; '.join(vetoes)}). Dispatch guard to "
                           f"{self.p.cfg.zone_display(a['zone'])}; review fixed cameras."}})
        actions.append({"command": "notify", "params": {"message": f"[{s['assessment']['threat_level'].upper()}] "
                                                                   f"{a['message']}"}})
        flight = [x for x in actions if x["command"] in FLIGHT_COMMANDS]
        plan = {"actions": actions, "requires_approval": bool(flight), "replanned": bool(s.get("plan")),
                "rationale": ("drone verification within safety limits" if flight
                              else "drone vetoed by safety agent -> human/ground response")}
        cmds = ", ".join(x["command"] for x in actions)
        prefix = "Re-planned (safety veto): " if plan["replanned"] else "Proposed: "
        return {"plan": plan, "messages": _msg("response", "supervisor",
                                               prefix + cmds + (" (needs human approval)" if flight else ""))}

    # ------------------------------------------------------------------ human + execution
    def human_approval(self, s: IncidentState) -> dict:
        request = {"incident_id": s["incident_id"], "alert": s["alert"]["message"],
                   "threat": s["assessment"]["threat_level"],
                   "actions": [x["command"] for x in s["plan"]["actions"]],
                   "battery_needed_pct": s.get("plan_check", {}).get("battery_needed_pct")}
        if self.approver is not None:
            decision = self.approver(s)
        else:
            from langgraph.types import interrupt
            decision = interrupt(request)  # pauses the graph; resumed with Command(resume=...)
        decision = {"approved": bool(decision.get("approved")), "by": decision.get("by", "operator"),
                    "note": decision.get("note", "")}
        return {"approval": decision, "messages": _msg(
            "human", "supervisor", f"{'APPROVED' if decision['approved'] else 'REJECTED'} by {decision['by']}"
                                   + (f": {decision['note']}" if decision["note"] else ""))}

    def executor(self, s: IncidentState) -> dict:
        approved = s.get("approval", {}).get("approved", False)
        preflight_ok = s.get("preflight", {}).get("ok", False)
        results = []
        for act in s["plan"]["actions"]:
            if act["command"] in FLIGHT_COMMANDS and not (approved and preflight_ok):
                # belt and braces: the supervisor never routes here with an unapproved / unchecked flight plan
                results.append({**act, "ok": False, "skipped": "not approved" if not approved else "no pre-flight"})
                continue
            r = self.drone.execute(act["command"], act["params"], requested_by=f"incident:{s['incident_id']}")
            if not r["ok"] and "timeout" in r.get("error", ""):  # transient -> one retry
                r = self.drone.execute(act["command"], act["params"], requested_by=f"incident:{s['incident_id']}:retry")
                r["retried"] = True
            results.append({**act, **r})
            if not r["ok"] and act["command"] in FLIGHT_COMMANDS:  # abort remaining flight steps, tell a human
                self.drone.execute("notify", {"message": f"Drone action {act['command']} failed: {r['error']}. "
                                                         "Manual response required."})
                results.append({"command": "notify", "params": {"message": "fallback: manual response"}, "ok": True})
                break
        ok = all(x.get("ok") or x.get("skipped") for x in results)
        flew = any(x.get("ok") and x["command"] in FLIGHT_COMMANDS for x in results)
        # "executed" means the drone acted; a vetoed plan that only notified people is a ground response
        # (found by scripts/eval_agent.py: a pre-flight veto was listed as "executed")
        outcome = ("executed" if flew else "ground_response") if ok else "partially_failed"
        return {"execution": results, "outcome": outcome,
                "messages": _msg("executor", "supervisor",
                                 ", ".join(f"{x['command']}={'ok' if x.get('ok') else 'FAIL'}" for x in results))}

    # ------------------------------------------------------------------ supervisor
    def supervisor(self, s: IncidentState) -> dict:
        missing = [n for n, key in zip(PARALLEL_GATHER, ("perception", "history", "telemetry")) if key not in s]
        flight = bool(_flight(s.get("plan")))
        if missing:
            route: Any = missing if len(missing) > 1 else missing[0]
        elif "assessment" not in s:
            route = "security_analyst"
        elif not s["assessment"]["needs_response"]:
            return {"route": "end", "outcome": "logged_only",
                    "messages": _msg("supervisor", "all", "Threat below response threshold: log only.")}
        elif "safety" not in s:
            route = "safety"
        elif "plan" not in s:
            route = "response"
        elif flight and "plan_check" not in s:
            route = "safety"  # plan check
        elif flight and not s["plan_check"]["ok"]:
            route = "response"  # re-plan without the drone
        elif flight and "approval" not in s:
            route = "human_approval"
        elif flight and not s["approval"]["approved"]:
            return {"route": "end", "outcome": "rejected_by_human",
                    "messages": _msg("supervisor", "all", "Operator rejected plan; no drone action taken.")}
        elif flight and "preflight" not in s:
            route = "safety"  # pre-flight re-check
        elif flight and not s["preflight"]["ok"]:
            route = "response"  # state changed while waiting: ground response instead
        elif "execution" not in s:
            route = "executor"
        else:
            return {"route": "end", "messages": _msg("supervisor", "all", f"Incident closed: {s.get('outcome')}.")}
        label = ", ".join(route) if isinstance(route, list) else route
        return {"route": route, "messages": _msg("supervisor", label, f"-> {label}"
                                                 + (" (in parallel)" if isinstance(route, list) else ""))}

    def _build(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.graph import END, START, StateGraph

        g = StateGraph(IncidentState)
        g.add_node("supervisor", self.supervisor)
        workers = {"perception": self.perception_agent, "tracking": self.tracking_agent,
                   "telemetry": self.telemetry_agent,
                   "security_analyst": self.security_analyst_agent, "safety": self.safety_agent,
                   "response": self.response_agent, "human_approval": self.human_approval,
                   "executor": self.executor}
        for name, fn in workers.items():
            g.add_node(name, fn)
            g.add_edge(name, "supervisor")
        g.add_edge(START, "supervisor")
        # a list route fans out: those nodes run in the same super-step, then the supervisor runs once
        g.add_conditional_edges("supervisor", lambda s: s["route"], {**{k: k for k in workers}, "end": END})
        return g.compile(checkpointer=self.checkpointer or InMemorySaver())

    # ------------------------------------------------------------------ API
    @staticmethod
    def _initial_state(alert: Alert, result: FrameResult) -> IncidentState:
        f = result.frame
        return {
            "incident_id": f"INC-{uuid.uuid4().hex[:6]}",
            "alert": {**alert.to_dict(), "severity": alert.severity.value},
            "frame": {"frame_id": f.frame_id, "ts": f.timestamp.isoformat(), "ts_dt": f.timestamp,
                      "description": f.description, "source": f.source, "zone": f.telemetry.zone,
                      "telemetry": f.telemetry.to_dict()},
            "detections": [{"display": d.display_label, "action": d.action, "zone": d.zone,
                            "entity_id": d.entity_id, "object_type": d.object_type,
                            "verified": d.attributes.get("verified")} for d in result.detections],
            "messages": [],
        }

    def _store(self, out: dict) -> None:
        try:
            self.p.index.upsert_incident(incident_record(out, self.pending(out)))
        except Exception:  # the record is a convenience for Q&A; it must never break the response
            pass

    def handle(self, alert: Alert, result: FrameResult) -> dict[str, Any]:
        """Run the workflow. Returns final state, or state with '__interrupt__' if waiting for a human."""
        init = self._initial_state(alert, result)
        cfg = {"configurable": {"thread_id": init["incident_id"]}, "recursion_limit": 40,
               "run_name": f"incident-{alert.rule_id.lower()}", "tags": ["incident", alert.severity.value],
               "metadata": {"incident_id": init["incident_id"], "alert": alert.message}}
        out = self.graph.invoke(init, cfg)
        out.setdefault("incident_id", init["incident_id"])
        self._store(out)
        return out

    def resume(self, incident_id: str, approved: bool, by: str = "operator", note: str = "") -> dict[str, Any]:
        from langgraph.types import Command

        cfg = {"configurable": {"thread_id": incident_id}, "recursion_limit": 40,
               "run_name": "incident-human-decision", "tags": ["incident", "approved" if approved else "rejected"],
               "metadata": {"incident_id": incident_id, "by": by}}
        out = self.graph.invoke(Command(resume={"approved": approved, "by": by, "note": note}), cfg)
        self._store(out)
        return out

    def pending(self, state: dict) -> dict | None:
        intr = state.get("__interrupt__")
        return intr[0].value if intr else None


def incident_record(st: dict, pending: dict | None = None) -> dict[str, Any]:
    """Operator-facing summary of one incident (API list, dashboard, Q&A memory)."""
    a = st.get("alert", {})
    return {"incident_id": st["incident_id"], "alert_id": a.get("alert_id"), "rule_id": a.get("rule_id"),
            "alert": a.get("message"), "ts": a.get("timestamp"), "zone": a.get("zone"),
            "entity_id": a.get("entity_id"),
            "threat": st.get("assessment", {}).get("threat_level"),
            "status": "awaiting_approval" if pending else st.get("outcome", "closed"),
            "proposed_actions": pending["actions"] if pending else
            [x["command"] for x in st.get("plan", {}).get("actions", [])],
            "approval": st.get("approval"),
            "safety": {"capability": st.get("safety", {}).get("blockers"),
                       "plan_check": st.get("plan_check"), "preflight": st.get("preflight", {}).get("problems")},
            "trace": [f"{m['from']} -> {m['to']}: {m['content']}" for m in st.get("messages", [])
                      if m["from"] != "supervisor"],
            "messages": st.get("messages", []),
            "execution": st.get("execution", [])}


def sqlite_checkpointer(path):
    """Durable LangGraph checkpointer: an incident paused at the human-approval interrupt survives a
    process restart and can still be approved or rejected. Returns None when the optional
    `langgraph-checkpoint-sqlite` package is missing (callers fall back to in-memory)."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError:
        return None
    import sqlite3
    from pathlib import Path

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


def should_open_incident(alert: Alert) -> bool:
    return alert.severity.rank >= Severity.HIGH.rank
