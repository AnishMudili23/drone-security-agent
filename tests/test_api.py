"""HTTP API: health, ingestion, queries, agent, incident approval round-trip."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import drone_agent.api as api  # noqa: E402


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    return TestClient(api.app)


def frame(ts, desc, zone="main_gate", battery=80):
    return {"timestamp": f"2026-11-25T{ts}:00", "description": desc,
            "telemetry": {"lat": 18.52, "lon": 73.8567, "zone": zone, "battery_pct": battery}}


def test_health_reports_degraded_without_models(client):
    body = client.get("/health").json()
    assert body["status"] in {"ok", "degraded"} and "dependencies" in body
    assert body["dependencies"]["llm"] is False  # started with use_llm=False


def test_ingest_frame_returns_logs_and_alerts(client):
    r = client.post("/frames", json=frame("12:00", "Blue Ford F150 parked at garage", "garage")).json()
    assert r["logs"] == ["Blue Ford F150 spotted at garage, 12:00."] and r["alerts"] == []
    r = client.post("/frames", json=frame("00:01", "Person loitering near main gate")).json()
    assert r["alerts"][0]["rule_id"] == "LOITERING"
    assert r["incidents"][0]["status"] == "awaiting_approval"
    assert "x-request-id" in client.get("/health").headers


def test_incident_approval_round_trip(client):
    inc = client.post("/frames", json=frame("02:30", "Person climbing perimeter fence", "perimeter_fence")) \
        .json()["incidents"][0]
    assert client.get("/drone").json()["status"]["spotlight"] is False
    rec = client.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": True, "by": "guard"}).json()
    assert rec["status"] == "executed"
    assert client.get("/drone").json()["status"]["spotlight"] is True
    # deciding twice is rejected
    assert client.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": True}).status_code == 409
    assert client.post("/incidents/nope/decision", json={"approved": True}).status_code == 404


def test_scenario_query_search_ask_summary(client):
    out = client.post("/scenario/run").json()
    assert out["frames"] == 153 and out["alerts"] >= 9
    trucks = client.get("/query", params={"term": "truck"}).json()
    assert [t["ts"][11:16] for t in trucks] == ["11:58", "12:00", "13:10", "18:30", "18:32"]
    assert client.get("/alerts", params={"min_severity": "critical"}).json()
    assert client.get("/search", params={"q": "climbing"}).json()
    ans = client.post("/ask", json={"question": "How many times did the blue Ford F150 enter today?"}).json()
    assert "11:58" in ans["answer"] and ans["mode"] == "fallback"
    assert "frames" in client.get("/summary").json()["summary"]
    assert any(i["status"] == "awaiting_approval" for i in client.get("/incidents").json())


def test_pending_incident_survives_api_restart(client, tmp_path):
    """An incident waiting for a human must not be lost (or auto-decided) when the service restarts."""
    pytest.importorskip("langgraph.checkpoint.sqlite")
    inc = client.post("/frames", json=frame("02:30", "Person climbing perimeter fence", "perimeter_fence"))         .json()["incidents"][0]
    assert inc["status"] == "awaiting_approval"
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")  # restart: new process state
    restarted = TestClient(api.app)
    assert restarted.get("/health").json()["durable_incidents"] is True
    assert restarted.get("/drone").json()["status"]["spotlight"] is False  # nothing flew on restart
    listed = {i["incident_id"]: i for i in restarted.get("/incidents").json()}
    assert listed[inc["incident_id"]]["status"] == "awaiting_approval"
    rec = restarted.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": True, "by": "guard"}).json()
    assert rec["status"] == "executed"
    assert restarted.get("/drone").json()["status"]["spotlight"] is True
    # the decision itself is durable too: after another restart it cannot be decided again
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    again = TestClient(api.app)
    assert again.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": False}).status_code == 409


def test_falls_back_to_in_memory_without_checkpointer_package(monkeypatch, tmp_path):
    monkeypatch.setattr(api.settings, "use_vector_index", False)
    monkeypatch.setattr(api, "sqlite_checkpointer", lambda path: None)  # package missing
    api.S = api.State(use_llm=False, incident_db=tmp_path / "incidents.db")
    c = TestClient(api.app)
    assert c.get("/health").json()["durable_incidents"] is False
    inc = c.post("/frames", json=frame("02:30", "Person climbing perimeter fence", "perimeter_fence"))         .json()["incidents"][0]
    rec = c.post(f"/incidents/{inc['incident_id']}/decision", json={"approved": True}).json()
    assert rec["status"] == "executed"
