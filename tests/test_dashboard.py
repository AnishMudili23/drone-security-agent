"""Dashboard smoke test (Streamlit AppTest): every section renders, the patrol runs, an incident can be
approved through the UI and the drone acts only after that. Skips when streamlit is not installed."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def test_dashboard_runs_patrol_and_approves_incident():
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    assert len(at.tabs) == 9
    next(b for b in at.button if b.label == "⏩ Run all").click().run()
    assert not at.exception
    s = at.session_state
    assert s.pos == len(s.frames)
    pending = [i for i in s.incidents if s.responder.pending(i["state"])]
    assert pending, "serious alerts should be waiting for a human"
    assert not s.drone.state.spotlight  # nothing flew before approval
    next(b for b in at.button if b.label == "✅ Approve").click().run()
    assert not at.exception
    assert any(i["state"].get("outcome") == "executed" for i in at.session_state.incidents)
    assert any(e["command"] == "fly_to" and e["ok"] for e in at.session_state.drone.audit)
