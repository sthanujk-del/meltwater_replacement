"""Run a job locally. Usage: DATABASE_URL=... python scripts/run_job.py news|backfill|social|filter|all"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import jobs  # noqa: E402

job = sys.argv[1] if len(sys.argv) > 1 else "all"
fn = {"news": lambda: jobs.job_news(1), "backfill": lambda: jobs.job_news(7), "social": jobs.job_social,
      "filter": jobs.job_filter, "all": jobs.job_all}[job]
print(json.dumps(fn(), indent=2, default=str))
