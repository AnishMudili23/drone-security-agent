"""Video summarisation (bonus feature).

`one_sentence_summary` always works (deterministic, built from the index);
when an LLM is available `llm_summary` rewrites the facts into fluent prose.
The LLM only sees facts we computed, so it cannot invent events.
"""
from __future__ import annotations

from collections import Counter

from .index import FrameIndex
from .tracker import EntityTracker


def facts(index: FrameIndex, tracker: EntityTracker) -> dict:
    st = index.stats()
    alerts = index.alerts()
    worst = sorted(alerts, key=lambda a: (-a["severity_rank"], a["ts_epoch"]))[:3]
    vehicles = [t for t in tracker.tracks.values() if t.object_type == "vehicle"]
    people = [t for t in tracker.tracks.values() if t.object_type == "person"]
    repeat = [t for t in vehicles if len(t.entries) >= 2]
    return {
        "frames": st["frames"], "time_range": st["time_range"], "by_object": st["by_object"],
        "vehicles": sorted({t.label for t in vehicles}), "people_tracks": len(people),
        "repeat_vehicles": [(t.label, [e.strftime("%H:%M") for e in t.entries]) for t in repeat],
        "alerts_total": len(alerts), "alerts_by_severity": dict(Counter(a["severity"] for a in alerts)),
        "worst_alerts": [f"{a['ts'][11:16]} {a['message']}" for a in worst],
    }


def one_sentence_summary(index: FrameIndex, tracker: EntityTracker) -> str:
    f = facts(index, tracker)
    if not f["frames"]:
        return "No frames have been processed yet."
    start, end = (f["time_range"][0] or "")[11:16], (f["time_range"][1] or "")[11:16]
    veh = len(f["vehicles"])
    parts = [f"Between {start} and {end} the drone analysed {f['frames']} frames, tracking {veh} distinct "
             f"vehicle{'s' if veh != 1 else ''} and {f['people_tracks']} person sighting group"
             f"{'s' if f['people_tracks'] != 1 else ''}"]
    if f["repeat_vehicles"]:
        label, times = f["repeat_vehicles"][0]
        parts.append(f"a {label.title()} entered {len(times)} times ({', '.join(times)})")
    if f["alerts_total"]:
        crit = f["alerts_by_severity"].get("critical", 0)
        high = f["alerts_by_severity"].get("high", 0)
        parts.append(f"{f['alerts_total']} alerts were raised ({crit} critical, {high} high), the most serious being: "
                     f"{f['worst_alerts'][0].split(' ', 1)[1].rstrip('.')}")
    if len(parts) == 1:
        return parts[0] + "."
    return ", ".join(parts[:-1]) + ", and " + parts[-1] + "."


def llm_summary(llm, index: FrameIndex, tracker: EntityTracker) -> str:
    f = facts(index, tracker)
    prompt = ("Write ONE sentence (max 45 words) summarising this drone security patrol for the property "
              "owner. Use only these facts, mention the most serious incident and any repeat vehicle.\n"
              f"FACTS: {f}")
    return llm.invoke(prompt).content.strip()


def _title(label: str) -> str:
    return " ".join(w.upper() if w in {"suv", "bmw"} or any(c.isdigit() for c in w) else w.capitalize()
                    for w in label.split())


REPORT_SECTIONS = ("daily", "incidents", "vehicles", "people", "suspicious")


def security_report(index: FrameIndex, tracker: EntityTracker, cfg, sections=REPORT_SECTIONS) -> str:
    """Daily security report in Markdown: summary, incidents, vehicle activity, people, suspicious activity.

    Built only from stored facts (index + entity memory + incident records), so every line can be traced
    to a frame, an alert or an incident. Works with the LLM offline."""
    out = [f"# Security report: {cfg.property_name}"]
    alerts = index.alerts()
    if "daily" in sections:
        f = facts(index, tracker)
        out += ["", "## Daily summary", one_sentence_summary(index, tracker),
                f"- Frames analysed: {f['frames']}; detections by type: {f['by_object']}",
                f"- Alerts by severity: {f['alerts_by_severity'] or 'none'}"]
    if "incidents" in sections:
        incs = index.incidents()
        out += ["", "## Incident summary"]
        if not incs:
            out.append("No incidents were opened (no HIGH/CRITICAL alert reached the response team).")
        for r in incs:
            appr = r.get("approval") or {}
            dec = (("approved" if appr.get("approved") else "rejected") + f" by {appr.get('by')}") if appr else \
                "no human decision needed" if r["status"] != "awaiting_approval" else "waiting for a human"
            safety = r.get("safety") or {}
            vetoes = (safety.get("capability") or []) + ((safety.get("plan_check") or {}).get("problems") or []) + \
                (safety.get("preflight") or [])
            line = (f"- **{(r.get('ts') or '')[11:16]} {r['incident_id']}** [{(r.get('threat') or '').upper()}] "
                    f"{r.get('alert')} -> {r['status']}; actions: {', '.join(r.get('proposed_actions') or [])}; {dec}")
            if vetoes:
                line += f"; safety veto: {'; '.join(vetoes)}"
            out.append(line)
    if "vehicles" in sections:
        out += ["", "## Vehicle activity", "| Entity | Vehicle | Known | Seen | Entries | Zones |", "|---|---|---|---|---|---|"]
        vehicles = sorted((t for t in tracker.tracks.values() if t.object_type == "vehicle"), key=lambda t: t.first_seen)
        for t in vehicles:
            zones = sorted({z for _, z, _ in t.sightings})
            out.append(f"| {t.entity_id} | {_title(t.label)} | {'yes' if cfg.is_known_vehicle(t.label) else 'no'} | "
                       f"{t.first_seen:%H:%M}-{t.last_seen:%H:%M} ({len(t.sightings)}x) | "
                       f"{', '.join(e.strftime('%H:%M') for e in t.entries) or '-'} | {', '.join(zones)} |")
        if not vehicles:
            out.append("| - | none | | | | |")
    if "people" in sections:
        out += ["", "## People"]
        people = sorted((t for t in tracker.tracks.values() if t.object_type == "person"), key=lambda t: t.first_seen)
        for t in people:
            mins: dict[str, float] = {}
            for (t0, z0, _), (t1, _, _) in zip(t.sightings, t.sightings[1:]):
                mins[z0] = mins.get(z0, 0.0) + (t1 - t0).total_seconds() / 60
            stay = ", ".join(f"{cfg.zone_display(z)} {m:.0f} min" for z, m in mins.items() if m >= 1) or "brief"
            who = t.attributes.get("role") or "person"
            clothing = f" in {t.attributes['clothing']}" if t.attributes.get("clothing") else ""
            out.append(f"- {t.entity_id} {who}{clothing}: {t.first_seen:%H:%M}-{t.last_seen:%H:%M}, "
                       f"{len(t.sightings)} sightings; time in zones: {stay}")
        if not people:
            out.append("No people detected.")
    if "suspicious" in sections:
        out += ["", "## Suspicious activity (HIGH and CRITICAL alerts)"]
        serious = [a for a in alerts if a["severity_rank"] >= 3]
        for a in serious:
            ev = a.get("evidence") or {}
            why = ev.get("trigger") or ev.get("rule_trigger") or a["rule_id"]
            det = ev.get("detection") or {}
            check = "" if det.get("verified") is None else \
                ("; detector agreed" if det.get("verified") else "; detector did not confirm")
            out.append(f"- {a['ts'][11:16]} [{a['severity'].upper()}] {a['message']} (why: {why}{check}; "
                       f"`{a['alert_id']}`)")
        if not serious:
            out.append("None.")
    return "\n".join(out)
