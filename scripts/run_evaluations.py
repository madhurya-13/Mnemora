"""Run every MNEMORA evaluation suite and print the measured metrics.

Uses a temporary SQLite database by default so it never touches your real data.
Synthetic evaluation rows are created under a throw-away user and removed after
each suite; only the run summary is kept in the temporary database.

Usage:
    PYTHONPATH=backend python backend/.venv/bin/python scripts/run_evaluations.py
    PYTHONPATH=backend python backend/.venv/bin/python scripts/run_evaluations.py --database sqlite:///./evaluation.db
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.database.base import Base  # noqa: E402
from app.database.db import make_engine  # noqa: E402
from app.evaluation import runner  # noqa: E402
from app.models.user import User  # noqa: E402


async def _run(database_url: str) -> dict:
    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with factory() as db:
        owner = User(guest_session_hash="evaluation-cli-owner", username="Evaluation CLI", role="guest")
        db.add(owner)
        db.commit()
        db.refresh(owner)
        run_ids = await runner.run_suites(db, owner.user_id)
        summary = {}
        for run_id in run_ids:
            run = db.get(__import__("app.models.evaluation", fromlist=["EvaluationRun"]).EvaluationRun, run_id)
            if run is None:
                continue
            summary[run.suite] = {
                "status": run.status,
                "cases_total": run.cases_total,
                "cases_passed": run.cases_passed,
                "cases_failed": run.cases_failed,
                "cases_skipped": run.cases_skipped,
                "duration_ms": run.duration_ms,
                "metrics": run.metrics,
            }
    engine.dispose()
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=None, help="SQLAlchemy URL; defaults to a temporary SQLite file")
    args = parser.parse_args()
    if args.database:
        summary = asyncio.run(_run(args.database))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            summary = asyncio.run(_run(f"sqlite:///{Path(tmp, 'evaluation.sqlite3').as_posix()}"))
    print(json.dumps(summary, indent=2))
    return 0 if summary else 1


if __name__ == "__main__":
    raise SystemExit(main())
