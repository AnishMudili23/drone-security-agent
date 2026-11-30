"""Export the FastAPI OpenAPI schema -> frontend/openapi.json (the API contract for the React console).

    python scripts/export_openapi.py        # then: cd frontend && npm run gen:api  (-> src/api/schema.d.ts)

No server and no models needed. tests/test_api_contract.py fails if the committed file is out of date.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "frontend" / "openapi.json"


def schema_text() -> str:
    from drone_agent.api import app
    return json.dumps(app.openapi(), indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    OUT.write_text(schema_text(), encoding="utf-8")
    print(f"wrote {OUT}")
