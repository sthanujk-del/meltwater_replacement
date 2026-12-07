"""Import the agency master media list (data/media_list.xlsx) into media_outlets / outlet_domains / outlet_handles.
Idempotent. Usage: python scripts/import_media_list.py [path]   (needs DATABASE_URL)"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.importer import import_xlsx  # noqa: E402

if __name__ == "__main__":
    from app.queue import migrate
    migrate()
    path = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "data" / "media_list.xlsx")
    print(import_xlsx(path))
