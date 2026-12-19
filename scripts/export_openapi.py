"""Write docs/openapi.json from the code:  uv run python -m scripts.export_openapi"""

import json
import os
from pathlib import Path

PATH = Path(__file__).parent.parent / "docs" / "openapi.json"


def render() -> str:
    from app.main import app

    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    # The app needs these to start, but the docs don't use a database.
    os.environ.setdefault("DATABASE_URL", "postgresql://unused")
    os.environ.setdefault("GOLDEN_ID_NAMESPACE", "unused")
    PATH.parent.mkdir(exist_ok=True)
    PATH.write_text(render())
