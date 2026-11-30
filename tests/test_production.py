"""Production concerns: API-key auth, data retention, and concurrency (simultaneous decisions, ingestion
while the agent is being queried)."""
import threading
from datetime import datetime, timedelta

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import drone_agent.api as api  # noqa: E402
from drone_agent.drone_api import FLIGHT_COMMANDS  # noqa: E402

FRAME = {"timestamp": "2026-11-25T02:30:00", "description": "Person climbing perimeter fence",
         "telemetry": {"lat": 18.52, "lon": 73.8567, "zone": "perimeter_fence"}}


@pytest.fixture
def state(monkeypatch, tmp_path):
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    return api.S


# ---- authentication --------------------------------------------------------------------------------
def test_api_is_open_without_a_key(state, monkeypatch):
    monkeypatch.setattr(api.settings, "api_key", "")
    c = TestClient(api.app)
    assert c.get("/alerts").status_code == 200 and c.get("/auth/check").json() == {"required": False, "valid": True}


def test_api_key_required_when_configured(state, monkeypatch):
    monkeypatch.setattr(api.settings, "api_key", "s3cret")
    c = TestClient(api.app)
    assert c.get("/health").status_code == 200  # liveness stays open for orchestrators
    assert c.get("/alerts").status_code == 401
    assert c.post("/frames", json=FRAME).status_code == 401
    assert c.get("/alerts", headers={"x-api-key": "wrong"}).status_code == 401
    assert c.get("/alerts", headers={"x-api-key": "s3cret"}).status_code == 200
    c.cookies.set("dsa_key", "s3cret")  # the console's cookie: covers <img> and the WebSocket
    assert c.get("/alerts").status_code == 200
    assert c.get("/auth/check").json() == {"required": True, "valid": True}


def test_websocket_rejects_missing_key(state, monkeypatch):
    monkeypatch.setattr(api.settings, "api_key", "s3cret")
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with TestClient(api.app).websocket_connect("/ws") as ws:
            ws.receive_json()
    c = TestClient(api.app)
    c.cookies.set("dsa_key", "s3cret")
    with c.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"


# ---- retention -------------------------------------------------------------------------------------
def test_prune_deletes_old_data_only(state, monkeypatch):
    monkeypatch.setattr(api.settings, "api_key", "")
    c = TestClient(api.app)
    c.post("/scenario/run")
    idx = state.pipeline.index
    before = idx.stats()
    # the simulated day is 2026-11-25; "now" = 26 Nov 06:00 -> keep the last 12 h only
    counts = idx.prune(0.5, now=datetime(2026, 11, 26, 6, 0))
    after = idx.stats()
    assert counts["frames"] > 0 and after["frames"] == before["frames"] - counts["frames"]
    assert all(r["ts"] >= "2026-11-25T18:00" for r in idx.frames_between(limit=10**6))
    assert idx.alerts() and all(r["ts"] >= "2026-11-25T18:00" for r in idx.alerts())
    assert "INTRUSION" not in {r["rule_id"] for r in idx.alerts()}  # the 02:30 alert is past retention
    assert idx.text_search("climbing") == []  # full-text rows of pruned frames are gone too
    assert c.post("/admin/prune", json={}).status_code == 422  # no value and no RETENTION_DAYS
    assert c.post("/admin/prune", json={"older_than_days": 3650}).json()["deleted"]["frames"] == 0


# ---- concurrency -----------------------------------------------------------------------------------
def _run(fn, n):
    out, errs = [], []

    def work(i):
        try:
            out.append(fn(i))
        except Exception as e:  # noqa: BLE001 - collected and asserted
            errs.append(e)
    ts = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out, errs


def test_simultaneous_decisions_on_one_incident_execute_once(state):
    inc = state.ingest(api.Frame(1, datetime(2026, 11, 25, 2, 30), FRAME["description"],
                                 api.Telemetry(datetime(2026, 11, 25, 2, 30), 18.52, 73.8567, 50, 90, 0,
                                               "perimeter_fence")))["incidents"][0]
    ok, errs = _run(lambda i: api.decide(inc["incident_id"], api.DecisionIn(approved=True, by=f"guard-{i}")), 8)
    assert len(ok) == 1 and len(errs) == 7
    assert all(isinstance(e, HTTPException) and e.status_code == 409 for e in errs)
    assert sum(e["command"] == "fly_to" for e in state.drone.audit) == 1  # the drone flew once, not 8 times


def test_simultaneous_decisions_on_different_incidents(state):
    api.run_scenario()
    pending = [r["incident_id"] for r in state.incident_log.values() if r["status"] == "awaiting_approval"]
    assert len(pending) == 4
    ok, errs = _run(lambda i: api.decide(pending[i], api.DecisionIn(approved=i % 2 == 0)), 4)
    assert not errs and len(ok) == 4
    assert {r["status"] for r in ok} <= {"executed", "rejected_by_human", "ground_response"}
    assert sorted(r["status"] == "rejected_by_human" for r in ok) == [False, False, True, True]
    assert not any(r["status"] == "awaiting_approval" for r in state.incident_log.values())


def test_ingest_while_the_agent_is_queried(state):
    t0 = datetime(2026, 11, 25, 12, 0)

    def work(i):
        if i % 2:
            return api.ask(api.AskIn(question="How many times did the blue Ford F150 enter today?"))
        ts = t0 + timedelta(minutes=i)
        return state.ingest(api.Frame(100 + i, ts, "Blue Ford F150 pickup truck entering through main gate",
                                      api.Telemetry(ts, 18.52, 73.8567, 50, 90, 0, "main_gate")))
    out, errs = _run(work, 20)
    assert not errs, errs[:2]
    assert state.pipeline.index.stats()["frames"] == 10
    assert not [e for e in state.drone.audit if e["command"] in FLIGHT_COMMANDS]


def test_state_is_created_once_even_when_two_threads_ask_at_the_same_time(monkeypatch):
    """Regression (hosted demo on a slow CPU): the warm start and the first request each built a State, and the
    day was replayed into the one that was then replaced."""
    import threading
    import time

    import drone_agent.api as api
    made = []

    class SlowState:
        def __init__(self):
            time.sleep(0.2)
            made.append(self)
    monkeypatch.setattr(api, "S", None)
    monkeypatch.setattr(api, "State", SlowState)
    got = []
    ts = [threading.Thread(target=lambda: got.append(api.state())) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(made) == 1 and all(g is made[0] for g in got)


def test_uptime_monitors_can_use_head():
    """Uptime monitors (and Render's own probe) send HEAD; it returned 405 on the hosted demo."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    import drone_agent.api as api
    c = TestClient(api.app)
    assert c.head("/ready").status_code == 200
    assert c.head("/", follow_redirects=False).status_code in (200, 307)
