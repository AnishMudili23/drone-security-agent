"""The frontend's types are generated from frontend/openapi.json. If an API model changes without
re-exporting, the React console would silently compile against a stale contract - so this fails."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
ROOT = Path(__file__).resolve().parent.parent


def test_committed_openapi_matches_the_api():
    spec = importlib.util.spec_from_file_location("export_openapi", ROOT / "scripts" / "export_openapi.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    committed = (ROOT / "frontend" / "openapi.json").read_text(encoding="utf-8")
    assert committed == mod.schema_text(), "run: python scripts/export_openapi.py && (cd frontend && npm run gen:api)"
