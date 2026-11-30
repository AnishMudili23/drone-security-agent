"""Explain an alert: "why did the system classify this as suspicious?"

Everything here is read back from what the pipeline already stored: the rule's own inputs and the frame /
detection facts (`Alert.evidence`, written by the rule engine), the entity's sightings (tracker), earlier
alerts (index) and what the incident team decided (incident record). No model is involved, so the
explanation is exactly what the deterministic system used - the LLM can quote it, not invent it.
"""
from __future__ import annotations

from .config import PropertyConfig
from .index import FrameIndex
from .tracker import EntityTracker


def explain_alert(alert_id: str, index: FrameIndex, tracker: EntityTracker, cfg: PropertyConfig) -> str:
    a = index.alert(alert_id)
    if a is None:
        known = ", ".join(r["alert_id"] for r in index.alerts()[-5:]) or "none"
        return f"No alert {alert_id}. Recent alert ids: {known}."
    ev = a.get("evidence") or {}
    t = a["ts"][11:16]
    lines = [f"{a['alert_id']} {a['rule_id']} ({a['severity'].upper()}) at {t}, {cfg.zone_display(a['zone'])}: "
             f"{a['message']}"]

    # 1. the rule and the values it decided on
    lines.append(f"WHY: rule {a['rule_id']} fires on {ev.get('rule_trigger') or 'its condition'}.")
    facts = []
    if "trigger" in ev:
        facts.append(f"trigger = {ev['trigger']}")
    if "dwell_min" in ev:
        facts.append(f"dwell {ev['dwell_min']} min (threshold {ev.get('loiter_threshold_min')} min)")
    if "zone_restricted_now" in ev:
        facts.append(f"zone restricted now = {ev['zone_restricted_now']}")
    if ev.get("restricted"):
        facts.append(f"zone restricted: {ev['restricted']}")
    if "flags" in ev:
        facts.append("flags: " + (", ".join(ev["flags"]) or "none") + "; not on known-vehicles list")
    if "entries" in ev:
        facts.append("entries today: " + ", ".join(ev["entries"]))
    for k, label in (("battery_pct", "battery %"), ("threshold_pct", "threshold %"), ("altitude_m", "altitude m"),
                     ("ceiling_m", "ceiling m"), ("distance_m", "distance m"), ("radius_m", "geofence radius m")):
        if k in ev:
            facts.append(f"{label} = {ev[k]}")
    if "night" in ev:
        facts.append(f"night = {ev['night']} (night hours {ev.get('night_hours')})")
    if facts:
        lines.append("RULE INPUTS: " + "; ".join(facts) + ".")
    if ev.get("superseded"):
        lines.append("Also matched (hidden as less specific): " + ", ".join(ev["superseded"]) + ".")
    if ev.get("normality"):
        lines.append("LEARNED NORMALITY (context from past days; did not decide this alert): "
                     + ev["normality"].get("summary", ""))

    # 2. the evidence frame and detection
    if "frame_id" in ev:
        lines.append(f"EVIDENCE: frame {ev['frame_id']} at {t} ({ev.get('frame_source')} caption, drone over "
                     f"{cfg.zone_display(ev.get('drone_zone', a['zone']))}): \"{ev.get('caption', '')}\"")
    det = ev.get("detection")
    if det:
        verified = det.get("verified")
        check = ("object detector agreed" if verified else "object detector did NOT see it") \
            if verified is not None else "no detector on simulated frames"
        lines.append(f"DETECTION: {det['label']}, action {det.get('action') or 'none'}, zone {det['zone']}, "
                     f"confidence {det.get('confidence')}; {check}.")

    # 3. entity memory and earlier alerts
    track = tracker.get(a.get("entity_id"))
    if track is not None:
        def fmt(xs):
            return "; ".join(f"{ts:%H:%M} {z} {act or ''}".strip() for ts, z, act in xs[:8])
        before = [x for x in track.sightings if x[0].isoformat() <= a["ts"]]
        after = [x for x in track.sightings if x[0].isoformat() > a["ts"]]
        lines.append(f"HISTORY AT ALERT TIME: {track.entity_id} seen {len(before)}x since {track.first_seen:%H:%M} "
                     f"({fmt(before)}).")
        if track.possible_match:
            pm = track.possible_match
            lines.append(f"POSSIBLE EARLIER SIGHTING (soft link, not merged; did not affect this alert): "
                         f"{pm['entity_id']}, {pm['reason']}.")
        if after:  # later sightings did not influence the decision; shown so the reviewer sees the outcome
            lines.append(f"SEEN AFTERWARDS: {fmt(after)}.")
    prior = [r for r in index.alerts() if a.get("entity_id") and r["entity_id"] == a["entity_id"]
             and r["alert_id"] != a["alert_id"] and r["ts"] < a["ts"]]
    if prior:
        lines.append("EARLIER ALERTS, SAME ENTITY: " + "; ".join(f"{r['ts'][11:16]} {r['rule_id']}" for r in prior))

    # 4. what the incident team did
    incidents = index.incidents(a["alert_id"])
    if not incidents:
        # said explicitly: the live 7B model read the playbook line below as "the drone was dispatched"
        lines.append("RESPONSE: no incident record for this alert - no drone action was taken or logged.")
    for inc in incidents:
        appr = inc.get("approval") or {}
        decision = ("approved" if appr.get("approved") else "rejected") + f" by {appr.get('by')}" if appr else "none"
        lines.append(f"RESPONSE: incident {inc['incident_id']}, threat {inc.get('threat')}, status {inc['status']}, "
                     f"actions {', '.join(inc.get('proposed_actions') or []) or 'none'}, human decision {decision}.")
        # say plainly whether the drone acted: the live 7B model turned a pending plan into "the drone is instructed
        # to hold position" when the status line alone said awaiting_approval
        done = [x["command"] for x in inc.get("execution") or [] if x.get("ok")]
        flew = [c for c in done if c not in ("notify", "log")]
        lines.append("DRONE ACTION: " + {
            "awaiting_approval": "NONE YET - the plan is waiting for a human decision; the drone has not acted.",
            "rejected_by_human": "NONE - the operator rejected the plan; the drone did not fly.",
            "logged_only": "NONE - the threat was below the response threshold; logged only.",
        }.get(inc["status"], (f"executed: {', '.join(done)}." if flew else
                              f"no flight; ground response only ({', '.join(done) or 'nothing executed'}).")))
        safety = inc.get("safety") or {}
        vetoes = (safety.get("capability") or []) + ((safety.get("plan_check") or {}).get("problems") or []) + \
                 (safety.get("preflight") or [])
        if vetoes:
            lines.append("SAFETY VETO: " + "; ".join(vetoes) + ".")
    if a.get("recommendation"):
        lines.append(f"RECOMMENDED PLAYBOOK (a recommendation, not a record of actions): {a['recommendation']}")
    if a.get("analyst_note"):
        lines.append(f"ANALYST NOTE (LLM, advisory only): {a['analyst_note']}")
    return "\n".join(lines)
