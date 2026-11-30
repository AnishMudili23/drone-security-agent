"""Streamlit security-operations dashboard for the Drone Security Analyst Agent.

    streamlit run app.py

Sections: Overview · Live monitoring · Drone telemetry · Object intelligence · Incidents & approval ·
Agent activity · Search · Reports · Ask the agent. The sidebar replays the simulated patrol; every
HIGH/CRITICAL alert opens an incident that the multi-agent team works and a human approves or rejects.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))

from drone_agent.agent import SecurityAnalystAgent  # noqa: E402
from drone_agent.config import PropertyConfig, settings  # noqa: E402
from drone_agent.drone_api import DroneControlAPI  # noqa: E402
from drone_agent.explain import explain_alert  # noqa: E402
from drone_agent.index import FrameIndex, HashEmbedder, VectorIndex  # noqa: E402
from drone_agent.llm import get_llm  # noqa: E402
from drone_agent.multi_agent import IncidentResponder, should_open_incident  # noqa: E402
from drone_agent.pipeline import SecurityPipeline  # noqa: E402
from drone_agent.simulator import build_day_scenario  # noqa: E402
from drone_agent.summarizer import REPORT_SECTIONS, llm_summary, one_sentence_summary, security_report  # noqa: E402

st.set_page_config(page_title="Drone Security Analyst", page_icon="🛰️", layout="wide")
SEV_ICON = {"critical": "🟥", "high": "🟧", "medium": "🟨", "low": "🟦", "info": "⬜"}
AGENT_LABEL = {"perception": ("👁️", "Perception agent"), "tracking": ("🧭", "Tracking / memory agent"),
               "telemetry": ("📡", "Telemetry agent"), "security_analyst": ("🛡️", "Security analyst"),
               "safety": ("🔋", "Safety agent"), "response": ("📋", "Response agent"),
               "human": ("🧑", "Human operator"), "executor": ("🚁", "Executor (drone API)"),
               "supervisor": ("🎛️", "Supervisor")}


def new_session():
    cfg = PropertyConfig.load()
    try:
        vec = VectorIndex(None)  # MiniLM embeddings (downloads once)
    except Exception:
        try:
            vec = VectorIndex(None, embedder=HashEmbedder())
        except Exception:  # chromadb missing -> keyword search fallback
            vec = None
    p = SecurityPipeline(cfg, index=FrameIndex(vector=vec))
    drone = DroneControlAPI(cfg)
    st.session_state.update(cfg=cfg, p=p, frames=build_day_scenario(cfg), pos=0, feed=[], alerts=[],
                            chat=[], agent=None, drone=drone, responder=IncidentResponder(p, drone),
                            incidents=[])


if "p" not in st.session_state:
    new_session()
S = st.session_state
p: SecurityPipeline = S.p
R: IncidentResponder = S.responder

# ---------------------------------------------------------------- sidebar: replay controls
with st.sidebar:
    st.header("🛰️ Drone Security Analyst")
    st.caption(S.cfg.property_name)
    use_llm = st.toggle("Use local LLM (Ollama)", value=settings.use_llm)
    review = st.toggle("LLM review of high/critical alerts", value=False)
    batch = st.number_input("Frames per step", 1, 200, 20)
    c1, c2 = st.columns(2)
    step = c1.button("▶ Step")
    run_all = c2.button("⏩ Run all")
    if st.button("↺ Reset"):
        new_session()
        st.rerun()
    with st.expander("🚁 Drone failure injection (demos)"):
        force_batt = st.checkbox("Force battery level", value=False)
        batt = st.slider("Battery %", 5, 100, 24, disabled=not force_batt)
        link_down = st.checkbox("Telemetry link down", value=False)
        fail_n = st.number_input("Inject N command failures", 0, 5, 0)
        if st.button("Apply failures"):
            S.drone.fail_next = int(fail_n)
        if st.button("Apply battery / link now"):  # e.g. to show the pre-flight re-check on a pending incident
            if force_batt:
                S.drone.state.battery_pct = batt
            S.drone.state.link_ok = not link_down
    st.progress(S.pos / len(S.frames), text=f"{S.pos}/{len(S.frames)} frames")

if S.agent is None or (S.agent.llm is None) == use_llm:
    S.agent = SecurityAnalystAgent(p, get_llm() if use_llm else None, drone=S.drone)
p.alert_reviewer = (lambda a, ctx: S.agent.review_alert(a, ctx)) if review and S.agent.llm else None


def advance(n: int):
    for f in S.frames[S.pos:S.pos + n]:
        r = p.process(f)
        S.drone.sync_from_telemetry(f.telemetry)
        if force_batt:
            S.drone.state.battery_pct = batt
        S.drone.state.link_ok = not link_down
        for a in r.alerts:
            if should_open_incident(a):
                S.incidents.append({"alert": a, "state": R.handle(a, r)})
        tel = f.telemetry
        S.feed.append(f"`{f.timestamp:%H:%M}` **{S.cfg.zone_display(tel.zone)}** · alt {tel.altitude_m:.0f} m · "
                      f"🔋 {tel.battery_pct:.0f}% — {f.description}"
                      + "".join(f"  \n&nbsp;&nbsp;📝 {line}" for line in r.logs))
        S.alerts.extend(r.alerts)
        S.pos += 1
    p.index.commit()


if step or run_all:
    with st.spinner("Processing frames..."):
        advance(len(S.frames) if run_all else int(batch))
    if run_all:
        p.context.finalize()


def status_of(inc) -> str:
    if R.pending(inc["state"]):
        return "⏸ awaiting approval"
    return {"executed": "✅ executed", "partially_failed": "⚠️ partially failed",
            "rejected_by_human": "⛔ rejected", "logged_only": "📝 logged only"}.get(
        inc["state"].get("outcome"), inc["state"].get("outcome") or "closed")


def safety_stage(content: str) -> str:
    c = content.lower()
    if c.startswith("plan check") or c.startswith("veto plan"):
        return "plan check"
    if "pre-flight" in c:
        return "pre-flight"
    return "capability"


def agent_timeline(stt: dict) -> None:
    """The incident as a step list: which agent concluded what, vetoes highlighted, human step pending."""
    for msg in stt["messages"]:
        if msg["from"] == "supervisor":
            if "in parallel" in msg["content"]:
                st.caption("🎛️ Supervisor: perception, tracking and telemetry run in parallel")
            continue
        icon, name = AGENT_LABEL.get(msg["from"], ("•", msg["from"]))
        if msg["from"] == "safety":
            name += f" ({safety_stage(msg['content'])})"
        mark = "⛔" if "VETO" in msg["content"] or "REJECTED" in msg["content"] else "✓"
        st.markdown(f"{mark} {icon} **{name}**  \n&nbsp;&nbsp;&nbsp;&nbsp;{msg['content']}")
    if R.pending(stt):
        st.markdown("⏳ 🧑 **Human approval required** - no drone action until a person decides.")


serious_open = [i for i in S.incidents if R.pending(i["state"])]
tabs = st.tabs(["🛰️ Overview", "📹 Live monitoring", "🚁 Drone telemetry", "🚗 Object intelligence",
                f"🚨 Incidents & approval{f' ({len(serious_open)})' if serious_open else ''}", "🧠 Agent activity",
                "🔎 Search", "📄 Reports", "💬 Ask the agent"])
(tab_over, tab_live, tab_tel, tab_obj, tab_inc, tab_act, tab_search, tab_rep, tab_chat) = tabs

# ---------------------------------------------------------------- overview
with tab_over:
    if not S.pos:
        st.info("Replay the patrol from the sidebar (▶ Step or ⏩ Run all). Every frame is perceived, tracked, "
                "indexed and checked by deterministic rules; HIGH/CRITICAL alerts open multi-agent incidents.")
    elif serious_open:
        st.error(f"**ACTION NEEDED** - {len(serious_open)} incident(s) awaiting human approval. "
                 "See *Incidents & approval*.")
    elif any(a.severity.rank >= 3 for a in S.alerts):
        st.warning("Serious alerts today - all incidents handled.")
    else:
        st.success("All clear - no serious alerts.")
    stats = p.index.stats()
    ds = S.drone.get_status()
    sev = stats["by_severity"]
    m = st.columns(6)
    m[0].metric("Frames analysed", stats["frames"])
    m[1].metric("Alerts", stats["alerts"], f"{sev.get('critical', 0)} critical · {sev.get('high', 0)} high",
                delta_color="off")
    m[2].metric("Tracked objects", len(p.tracker.tracks))
    m[3].metric("Incidents", len(S.incidents), f"{len(serious_open)} awaiting", delta_color="off")
    m[4].metric("Safety vetoes", sum(1 for i in S.incidents for x in i["state"].get("messages", [])
                                     if x["from"] == "safety" and "VETO" in x["content"]))
    m[5].metric("Drone", f"{ds['battery_pct']:.0f}%", f"{ds['status']} · {ds['zone']}"
                + ("" if ds["link_ok"] else " · LINK DOWN"), delta_color="off")
    if S.pos:
        st.markdown("**Today in one sentence:** " + one_sentence_summary(p.index, p.tracker))
        left, right = st.columns([3, 2])
        with left:
            st.markdown("**Alerts per hour**")
            per_hour = {f"{h:02d}": 0 for h in range(24)}
            for a in S.alerts:
                per_hour[f"{a.timestamp.hour:02d}"] += 1
            st.bar_chart({"alerts": per_hour}, x_label="hour of day", y_label="alerts", height=220)
        with right:
            st.markdown("**Most serious alerts**")
            for a in sorted(S.alerts, key=lambda a: (-a.severity.rank, a.timestamp))[:5]:
                st.markdown(f"{SEV_ICON[a.severity.value]} `{a.timestamp:%H:%M}` **{a.severity.value.upper()}** "
                            f"{a.message} <small>`{a.alert_id}`</small>", unsafe_allow_html=True)

# ---------------------------------------------------------------- live monitoring
with tab_live:
    col_feed, col_alerts = st.columns([3, 2])
    with col_feed:
        st.markdown("**Patrol feed** (newest first)")
        with st.container(height=460):
            for line in reversed(S.feed[-150:]):
                st.markdown(line)
    with col_alerts:
        st.markdown("**Alerts**")
        with st.container(height=490):
            for a in reversed(S.alerts):
                st.markdown(f"{SEV_ICON[a.severity.value]} **{a.severity.value.upper()}** · {a.message}  \n"
                            f"<small>→ {a.analyst_note or a.recommendation}</small>", unsafe_allow_html=True)
    st.divider()
    st.markdown("**Real footage: what the perception stack sees** (cached Qwen2.5-VL captions + YOLOv8n boxes; "
                "re-run with `python scripts/eval_vlm.py --refresh`)")
    preds_path, det_path = ROOT / "data/eval/vlm_predictions.json", ROOT / "data/eval/detector_predictions.json"
    if preds_path.exists():
        preds = json.loads(preds_path.read_text(encoding="utf-8"))
        dets = json.loads(det_path.read_text(encoding="utf-8")) if det_path.exists() else {}
        clips = sorted({Path(k).name.rsplit("_", 1)[0] for k in preds})
        clip = st.selectbox("Clip", clips, index=clips.index("person_walking_night")
                            if "person_walking_night" in clips else 0)
        frames = sorted(k for k in preds if Path(k).name.startswith(clip))
        cols = st.columns(4)
        from drone_agent.perception import CaptionParser
        from drone_agent.perception.fusion import fuse
        parser = CaptionParser(S.cfg)
        for i, k in enumerate(frames[:8]):
            with cols[i % 4]:
                img_path = ROOT / k
                boxes = dets.get(k, {}).get("objects", [])
                if img_path.exists():
                    try:
                        import cv2
                        img = cv2.imread(str(img_path))
                        for o in boxes:
                            x1, y1, x2, y2 = o["box"]
                            color = (0, 200, 255) if o["cls"] == "person" else (255, 160, 0)
                            cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
                        st.image(img[:, :, ::-1], width="stretch")
                    except Exception:
                        st.image(str(img_path), width="stretch")
                parsed = fuse(parser.parse(preds[k]["caption"], "main_gate"), dets.get(k), "main_gate")
                tags = ", ".join(f"{d.object_type}{'✓' if d.attributes.get('verified') else ''}"
                                 + (f" ×{d.count}" if d.count > 1 else "") for d in parsed) or "nothing"
                st.caption(f"**Parsed:** {tags} · YOLO boxes: {len(boxes)}  \n{preds[k]['caption'][:160]}…")
    else:
        st.caption("No cached VLM predictions found.")

# ---------------------------------------------------------------- drone telemetry
with tab_tel:
    ds = S.drone.get_status()
    m = st.columns(5)
    m[0].metric("Battery", f"{ds['battery_pct']:.0f}%", f"~{ds['est_flight_minutes']} min flight", delta_color="off")
    m[1].metric("Altitude", f"{ds['altitude_m']:.0f} m", f"ceiling {S.cfg.max_altitude_m:.0f} m", delta_color="off")
    m[2].metric("Status", ds["status"], ds["zone"], delta_color="off")
    m[3].metric("Link", "ok" if ds["link_ok"] else "DOWN")
    m[4].metric("Payload", ("💡 spotlight " if ds["spotlight"] else "") + ("⏺ recording" if ds["recording"] else "")
                or "idle")
    rows = p.index.frames_between(limit=10**6)
    if rows:
        import pandas as pd
        df = pd.DataFrame(rows)
        df["time"] = pd.to_datetime(df["ts"])
        c1, c2 = st.columns(2)  # two charts, never a dual axis
        c1.markdown("**Battery (%)**")
        c1.line_chart(df.set_index("time")["battery_pct"], height=220)
        c2.markdown("**Altitude (m)**")
        c2.line_chart(df.set_index("time")["altitude_m"], height=220)
        st.markdown("**Flight track** (telemetry positions)")
        st.map(df.rename(columns={"lat": "latitude", "lon": "longitude"})[["latitude", "longitude"]], size=3,
               height=300)
    else:
        st.info("No telemetry yet - replay the patrol.")
    if S.drone.audit:
        st.markdown("**Drone control API audit log** (every command, who asked, result)")
        st.dataframe([{k: e.get(k) for k in ("ts", "command", "requested_by", "ok", "error")}
                      for e in reversed(S.drone.audit)], width="stretch", height=240)

# ---------------------------------------------------------------- object intelligence
with tab_obj:
    tracks = sorted(p.tracker.tracks.values(), key=lambda t: t.first_seen)
    if not tracks:
        st.info("No objects tracked yet.")
    else:
        known = {v["label"].lower() for v in S.cfg.known_vehicles}
        table = []
        for t in tracks:
            mins: dict[str, float] = {}
            for (t0, z0, _), (t1, _, _) in zip(t.sightings, t.sightings[1:]):
                mins[z0] = mins.get(z0, 0.0) + (t1 - t0).total_seconds() / 60
            table.append({"id": t.entity_id, "type": t.object_type, "label": t.label,
                          "clothing / role": t.attributes.get("clothing") or t.attributes.get("role") or "",
                          "known": ("yes" if t.label in known else "no") if t.object_type == "vehicle" else "",
                          "first": f"{t.first_seen:%H:%M}", "last": f"{t.last_seen:%H:%M}",
                          "sightings": len(t.sightings), "entries": ", ".join(f"{e:%H:%M}" for e in t.entries),
                          "time in zones (min)": ", ".join(f"{z} {v:.0f}" for z, v in mins.items() if v >= 1)})
        f1, f2 = st.columns([1, 3])
        kind = f1.selectbox("Type", ["all", "vehicle", "person", "animal", "package"])
        st.dataframe([r for r in table if kind == "all" or r["type"] == kind], width="stretch", hide_index=True)
        pick = f2.selectbox("Entity history", [t.entity_id for t in tracks])
        t = p.tracker.get(pick)
        st.markdown(f"**{t.entity_id} - {t.label}**: " + " → ".join(
            f"{ts:%H:%M} {S.cfg.zone_display(z)}{' (' + a + ')' if a else ''}" for ts, z, a in t.sightings))
        for a in [x for x in p.index.alerts() if x["entity_id"] == pick]:
            with st.expander(f"{SEV_ICON[a['severity']]} {a['ts'][11:16]} {a['message']} - why?"):
                st.code(explain_alert(a["alert_id"], p.index, p.tracker, S.cfg), language=None)

# ---------------------------------------------------------------- incidents & approval
with tab_inc:
    sts = [status_of(i) for i in S.incidents]
    m = st.columns(4)
    m[0].metric("Incidents", len(S.incidents))
    m[1].metric("Awaiting approval", sum(x.startswith("⏸") for x in sts))
    m[2].metric("Executed", sum(x.startswith("✅") for x in sts))
    m[3].metric("Rejected / logged", sum(x.startswith(("⛔", "📝")) for x in sts))
    if not S.incidents:
        st.info("Run the patrol - every HIGH/CRITICAL alert opens an incident here.")
    for k, inc in reversed(list(enumerate(S.incidents))):
        a, stt = inc["alert"], inc["state"]
        with st.expander(f"{SEV_ICON[a.severity.value]} {a.timestamp:%H:%M} · {a.message} — {status_of(inc)}",
                         expanded=bool(R.pending(stt))):
            left, right = st.columns([3, 2])
            with left:
                st.markdown(f"**INCIDENT {stt['incident_id']}** · threat "
                            f"**{stt.get('assessment', {}).get('threat_level', '?').upper()}**")
                agent_timeline(stt)
            with right:
                st.markdown("**Why was this flagged?**")
                st.code(explain_alert(a.alert_id, p.index, p.tracker, S.cfg), language=None)
            pend = R.pending(stt)
            if pend:
                st.warning(f"Drone actions waiting for a human: **{', '.join(pend['actions'])}** (threat: "
                           f"{pend['threat']}, battery needed ~{pend.get('battery_needed_pct')}%). Safety re-checks "
                           "the drone right before flying.")
                b1, b2 = st.columns(2)
                if b1.button("✅ Approve", key=f"ok{k}"):
                    inc["state"] = R.resume(stt["incident_id"], True, by="dashboard-operator")
                    S.drone.execute("return_to_dock", requested_by="post-incident")
                    st.rerun()
                if b2.button("⛔ Reject", key=f"no{k}"):
                    inc["state"] = R.resume(stt["incident_id"], False, by="dashboard-operator")
                    st.rerun()
            if stt.get("execution"):
                st.dataframe([{"command": x["command"], "ok": x.get("ok"), "detail": x.get("detail") or
                               x.get("error") or x.get("skipped", ""), "retried": x.get("retried", False)}
                              for x in stt["execution"]], width="stretch")

# ---------------------------------------------------------------- agent activity
with tab_act:
    msgs = [(inc["state"]["incident_id"], inc["alert"], m) for inc in S.incidents
            for m in inc["state"]["messages"] if m["from"] != "supervisor"]
    if not msgs:
        st.info("No agent activity yet.")
    else:
        counts: dict[str, int] = {}
        for _, _, m_ in msgs:
            counts[m_["from"]] = counts.get(m_["from"], 0) + 1
        cols = st.columns(len(counts))
        for c, (name, n) in zip(cols, counts.items()):
            c.metric(AGENT_LABEL.get(name, ("", name))[1], n)
        who = st.multiselect("Agents", list(counts), default=list(counts))
        only_veto = st.checkbox("Only vetoes and rejections")
        for iid, a, m_ in msgs:
            if m_["from"] not in who or (only_veto and "VETO" not in m_["content"] and "REJECT" not in m_["content"]):
                continue
            icon, name = AGENT_LABEL.get(m_["from"], ("•", m_["from"]))
            st.markdown(f"`{a.timestamp:%H:%M}` `{iid}` {icon} **{name}** → {m_['to']}: {m_['content']}")

# ---------------------------------------------------------------- search
with tab_search:
    st.markdown("**Structured query** (SQLite index)")
    c = st.columns(5)
    term = c[0].text_input("Object / term", "truck")
    zone = c[1].selectbox("Zone", [""] + list(S.cfg.zones))
    start = c[2].text_input("From (HH:MM)", "")
    end = c[3].text_input("To (HH:MM)", "")
    otype = c[4].selectbox("Object type", ["", "person", "vehicle", "animal", "package"])
    rows = p.index.query_detections(term or None, otype or None, zone or None, start=start or None, end=end or None)
    st.dataframe([{k: r[k] for k in ("ts", "entity_id", "object_type", "label", "action", "zone", "log_line")}
                  for r in rows], width="stretch")
    sem = st.text_input("Semantic search (meaning, not keywords)", "someone acting suspiciously near the fence at night")
    if sem:
        st.dataframe(p.index.semantic_search(sem, 5), width="stretch")
    alerts = p.index.alerts()
    if alerts:
        st.markdown("**Explain an alert**")
        aid = st.selectbox("Alert", [a["alert_id"] for a in alerts],
                           format_func=lambda x: next(f"{x} {a['ts'][11:16]} {a['message']}" for a in alerts
                                                      if a["alert_id"] == x))
        st.code(explain_alert(aid, p.index, p.tracker, S.cfg), language=None)
    with st.expander("Context window the agent sees"):
        st.code(p.context.build(5000) or "(process some frames first)", language=None)

# ---------------------------------------------------------------- reports
with tab_rep:
    secs = st.multiselect("Sections", list(REPORT_SECTIONS), default=list(REPORT_SECTIONS))
    rep = security_report(p.index, p.tracker, S.cfg, tuple(secs) or REPORT_SECTIONS)
    st.download_button("⬇ Download report (Markdown)", rep, file_name="security_report.md")
    st.markdown(rep)
    if S.agent.llm and S.pos and st.button("✨ LLM narrative summary (from the same facts)"):
        st.success(llm_summary(S.agent.llm, p.index, p.tracker))

# ---------------------------------------------------------------- chat
with tab_chat:
    st.caption(f"Mode: {'LLM (' + S.agent.llm.model + ')' if S.agent.llm else 'offline fallback'} · "
               "try: *Why was the 02:30 event flagged?* · *How many times did the blue truck enter?* · "
               "*Did the drone respond to the intrusion?*")
    for role, text in S.chat:
        st.chat_message(role).write(text)
    q = st.chat_input("Ask about the patrol")
    if q:
        st.chat_message("user").write(q)
        with st.spinner("Analysing..."):
            ans = S.agent.ask(q)
        msg = ans.text + (f"\n\n_tools: {', '.join(ans.tool_calls)}_" if ans.tool_calls else "")
        st.chat_message("assistant").write(msg)
        S.chat += [("user", q), ("assistant", msg)]
