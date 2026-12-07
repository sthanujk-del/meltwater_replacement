"""Create the schema and seed accounts + searches. Usage: DATABASE_URL=... python scripts/init_db.py [--samples]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import init_schema  # noqa: E402
from app.seed import seed  # noqa: E402

init_schema()
print(seed(with_samples="--samples" in sys.argv))
