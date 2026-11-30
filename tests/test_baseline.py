"""Learned normality: model, frame policy, pipeline integration, API, agent. Offline and model-free."""
from datetime import date, datetime

import pytest

from drone_agent.baseline import MIN_DAYS, ActivityBaseline, daypart, default_baseline
from drone_agent.index import FrameIndex, HashEmbedder, VectorIndex
from drone_agent.models import Detection
from drone_agent.pipeline import SecurityPipeline
from drone_agent.simulator import build_day_scenario, history_days
from tests.conftest import needs_chroma


@pytest.fixture(scope="module")
def baseline(cfg):
    return default_baseline(cfg)


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 11, 25, h, m)


def det(otype, label, zone, **attrs):
    return Detection(otype, label, zone, attributes=attrs)


# ---- history generator -------------------------------------------------------------------
def test_history_is_deterministic_and_dated_before_the_test_day(cfg):
    a, b = history_days(cfg, 7, seed=3), history_days(cfg, 7, seed=3)
    assert [f.description for d in a for f in d] == [f.description for d in b for f in d]
    days = {f.timestamp.date() for d in a for f in d}
    assert max(days) < date(2026, 11, 25) and len(a) == 7


def test_history_has_no_night_people_by_design(cfg, baseline):
    # the routine never contains a person at night: anything there is unusual by construction
    for h in (23, 0, 1, 2, 3):
        assert baseline.days_seen("main_gate", h, "person") == 0


# ---- scoring --------------------------------------------------------------------------------
def test_regular_vehicle_at_usual_time_is_typical(cfg, baseline):
    a = baseline.assess(det("vehicle", "white toyota camry", "main_gate", vehicle_type="car"), at("06:45"), cfg)
    assert not a["unusual"] and a["regular"] and a["summary"].startswith("Typical")


def test_person_at_gate_at_night_is_unusual_with_counts(cfg, baseline):
    a = baseline.assess(det("person", "person", "main_gate"), at("00:01"), cfg)
    assert a["unusual"] and a["days_seen"] == 0 and a["days"] == 14
    assert "0 of 14 past days" in a["summary"]


def test_never_seen_vehicle_is_unusual_even_at_a_busy_time(cfg, baseline):
    a = baseline.assess(det("vehicle", "blue ford f150", "main_gate", vehicle_type="truck"), at("08:15"), cfg)
    assert a["unusual"] and "never been seen" in a["summary"]


def test_random_hour_routine_uses_daypart_not_just_the_hour(cfg, baseline):
    # the dog comes daily but at a random hour: rare in a +/-1 h window, common in the morning
    a = baseline.assess(det("animal", "dog", "backyard"), at("10:10"), cfg)
    assert not a["unusual"]


def test_regular_at_odd_time_is_a_note_not_an_anomaly(cfg, baseline):
    a = baseline.assess(det("vehicle", "red honda civic", "parking_lot", vehicle_type="car"), at("14:20"), cfg)
    assert not a["unusual"] and a["notes"] and a["summary"].startswith("Off-schedule")


def test_people_arriving_with_a_regular_vehicle_are_its_party(cfg, baseline):
    dets = [det("vehicle", "red honda civic", "parking_lot", vehicle_type="car"),
            det("person", "person", "parking_lot")]
    out = baseline.assess_frame(dets, at("14:20"), cfg)
    assert not out[1]["unusual"] and "arrived with Red Honda Civic" in out[1]["summary"]


def test_animals_are_never_security_anomalies(cfg, baseline):
    a = baseline.assess(det("animal", "deer", "perimeter_fence"), at("23:50"), cfg)
    assert not a["unusual"] and a["notes"]


def test_abstains_without_enough_history(cfg):
    b = ActivityBaseline.learn(cfg, history_days(cfg, MIN_DAYS - 1))
    a = b.assess(det("person", "person", "main_gate"), at("00:01"), cfg)
    assert not a["unusual"] and "not enough history" in a["summary"]


def test_daypart_wraps_midnight():
    assert daypart(23) == daypart(2) == "night" and daypart(6) == "morning" and daypart(20) == "evening"


def test_round_trip_save_load(cfg, baseline, tmp_path):
    p = tmp_path / "baseline.json"
    baseline.save(p)
    again = ActivityBaseline.load(p)
    d = det("vehicle", "white delivery van", "main_gate", vehicle_type="van")
    assert again.assess(d, at("08:15"), cfg) == baseline.assess(d, at("08:15"), cfg)


# ---- pipeline integration -----------------------------------------------------------------
@pytest.fixture(scope="module")
def day_with_baseline(cfg, baseline):
    p = SecurityPipeline(cfg, index=FrameIndex(), baseline=baseline)
    return p, p.run(build_day_scenario(cfg))


def test_baseline_never_changes_alerts(cfg, day_with_baseline):
    p, res = day_with_baseline
    plain = SecurityPipeline(cfg, index=FrameIndex()).run(build_day_scenario(cfg))
    assert [(a.rule_id, a.message) for r in res for a in r.alerts] == \
           [(a.rule_id, a.message) for r in plain for a in r.alerts]


def test_one_anomaly_per_visit(day_with_baseline):
    p, _ = day_with_baseline
    recs = p.anomaly_records()
    got = [(r["ts"][11:16], r["label"], r["sightings"]) for r in recs]
    assert got == [("00:01", "Person in dark hoodie", 4), ("02:30", "Person", 3), ("11:58", "Blue Ford F150", 3),
                   ("18:30", "Blue Ford F150", 2), ("22:40", "Black SUV", 3)]


def test_baseline_catches_the_first_f150_visit_that_no_rule_flags(day_with_baseline):
    p, _ = day_with_baseline
    first = p.anomaly_records()[2]
    assert first["label"] == "Blue Ford F150" and first["alert_ids"] == [] and not first["caught_by_rules"]


def test_routine_events_are_not_anomalies(day_with_baseline):
    p, _ = day_with_baseline
    labels = {r["label"] for r in p.anomaly_records()}
    assert not labels & {"White Toyota Camry", "White Delivery Van", "Courier", "Dog", "Red Honda Civic", "Deer"}


def test_alerts_carry_normality_context(day_with_baseline):
    p, res = day_with_baseline
    alerts = {a.rule_id: a for r in res for a in r.alerts}
    assert alerts["RESTRICTED_ZONE"].evidence["normality"]["summary"].startswith("Typical")  # warehouse staff
    assert alerts["LOITERING"].evidence["normality"]["unusual"] is True
    assert "normality" not in alerts["BATTERY_LOW"].evidence  # drone telemetry has no tracked object


def test_explanation_mentions_normality_as_context(cfg, day_with_baseline):
    from drone_agent.explain import explain_alert
    p, res = day_with_baseline
    rz = next(a for r in res for a in r.alerts if a.rule_id == "RESTRICTED_ZONE")
    text = explain_alert(rz.alert_id, p.index, p.tracker, cfg)
    assert "LEARNED NORMALITY (context from past days; did not decide this alert)" in text


def test_agent_offline_answers_unusual_question(day_with_baseline):
    from drone_agent.agent import SecurityAnalystAgent
    p, _ = day_with_baseline
    ans = SecurityAnalystAgent(p, llm=None).ask("Was anything unusual today?").text
    assert "Blue Ford F150" in ans and "NO rule alert (baseline only)" in ans and "14 days" in ans


# ---- embedding batching (replay speed fix) ------------------------------------------------
@needs_chroma
def test_search_sees_frames_still_waiting_to_be_embedded(cfg):
    idx = FrameIndex(vector=VectorIndex(None, embedder=HashEmbedder(), collection="batch_flush"))
    p = SecurityPipeline(cfg, index=idx)
    for f in build_day_scenario(cfg)[:20]:  # per-frame commits, fewer than one batch
        p.process(f, commit=True)
    assert idx._pending_vec, "embeddings should be batched, not written per frame"
    hits = idx.semantic_search("person climbing the perimeter fence", 3)
    assert not idx._pending_vec and any("climbing" in h["text"].lower() for h in hits)


# ---- API ------------------------------------------------------------------------------------
@pytest.fixture
def client(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from drone_agent import api
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    monkeypatch.setattr(api.settings, "use_baseline", True)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    return TestClient(api.app), api


def test_api_anomalies_and_profile(client):
    c, _ = client
    assert c.get("/anomalies").json() == []
    c.post("/scenario/run")
    an = c.get("/anomalies").json()
    assert len(an) == 5 and sum(not a["caught_by_rules"] for a in an) == 1
    assert all(not k.startswith("_") for a in an for k in a)  # internal fields never leak
    prof = c.get("/baseline", params={"kind": "person"}).json()
    assert prof["days"] == 14 and prof["kinds"] == ["person"]
    gate = next(r for r in prof["rows"] if r["zone"] == "main_gate")
    assert len(gate["hours"]) == 24 and gate["hours"][0] == 0.0  # nobody at the gate at midnight, historically
    assert ["white toyota camry", 12] in prof["regular_vehicles"]


def test_api_baseline_can_be_disabled(client, monkeypatch, tmp_path):
    c, api = client
    monkeypatch.setattr(api.settings, "use_baseline", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents2.db")
    c.post("/scenario/run")
    assert c.get("/anomalies").json() == [] and c.get("/baseline").status_code == 404
