import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("USE_LLM", "0")  # unit tests are deterministic; LLM tests opt in
# The offline suite must not touch the network. .env turns LangSmith tracing on for the app; before this line the
# tests were uploading traces (scripts/langsmith_evidence.py showed ~900 test-made incident runs). load_dotenv
# does not override variables that are already set, so setting them here wins. Live tests keep it on if asked.
if os.environ.get("RUN_LLM_TESTS") != "1":
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"

# Core dependencies are required (optional ones like chromadb, fastapi, ultralytics skip per test). Without them
# the suite used to show dozens of import failures; an external review hit exactly that (34 failed, 29 errors)
# because LangGraph was not installed. Checked here, before the drone_agent imports below: fail once, with the fix.
import importlib.util  # noqa: E402

_MISSING = [m for m in ("numpy", "langgraph", "langchain_core", "langchain")
            if importlib.util.find_spec(m) is None]
if _MISSING:
    pytest.exit(f"Core dependencies missing: {', '.join(_MISSING)}. Install them with: "
                f"pip install -r requirements.txt", returncode=4)


from drone_agent.config import PropertyConfig  # noqa: E402
from drone_agent.index import FrameIndex, HashEmbedder, VectorIndex  # noqa: E402
from drone_agent.models import Frame, Telemetry  # noqa: E402
from drone_agent.pipeline import SecurityPipeline  # noqa: E402
from drone_agent.simulator import build_day_scenario  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return PropertyConfig.load()


def make_frame(cfg, fid, hhmm, desc, zone="main_gate", battery=80.0, altitude=50.0, status="patrol",
               lat=None, lon=None):
    h, m = map(int, hhmm.split(":"))
    ts = datetime(2026, 11, 25, h, m)
    zlat, zlon = cfg.zone_coords(zone)
    tel = Telemetry(ts, lat if lat is not None else zlat, lon if lon is not None else zlon, altitude, battery,
                    0.0, zone, status)
    return Frame(fid, ts, desc, tel)


@pytest.fixture
def frame_factory(cfg):
    def _f(*a, **k):
        return make_frame(cfg, *a, **k)
    return _f


@pytest.fixture
def pipeline(cfg):
    return SecurityPipeline(cfg, index=FrameIndex())


try:
    import chromadb  # noqa: F401
    HAS_CHROMA = True
except ImportError:  # vector tests skip; everything else still runs (SQLite FTS fallback)
    HAS_CHROMA = False

needs_chroma = pytest.mark.skipif(not HAS_CHROMA, reason="chromadb not installed")


@pytest.fixture(scope="session")
def day_run(cfg):
    """The full simulated day processed once (with an offline vector index when chromadb is present)."""
    vec = VectorIndex(None, embedder=HashEmbedder(), collection="day_test") if HAS_CHROMA else None
    idx = FrameIndex(vector=vec)
    p = SecurityPipeline(cfg, index=idx)
    results = p.run(build_day_scenario(cfg))
    return p, results
