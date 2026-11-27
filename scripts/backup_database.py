"""Back up (and verify) the MNEMORA database and vector index.

SQLite uses the online backup API, so a live application is safe. PostgreSQL is
not copied by this script: use `pg_dump` as documented in
docs/BACKUP_AND_RECOVERY.md. The Chroma directory is archived as a tarball.

Usage:
    python scripts/backup_database.py --out backups/
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sqlite3
import tarfile
from datetime import datetime, timezone
from pathlib import Path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_sqlite(source: Path, destination: Path) -> dict:
    if not source.is_file():
        raise FileNotFoundError(f"Database not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
        tables = dst.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    if integrity != "ok":
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"Backup failed integrity check: {integrity}")
    return {
        "path": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": _sha256(destination),
        "tables": tables,
        "integrity_check": integrity,
    }


def backup_chroma(source: Path, destination: Path) -> dict | None:
    if not source.is_dir():
        return None
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(destination, "w:gz") as archive:
        archive.add(source, arcname=source.name)
    return {
        "path": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": _sha256(destination),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="backend/memory_agent.db", help="SQLite file to back up")
    parser.add_argument("--chroma", default="backend/chroma_db", help="Chroma directory to archive")
    parser.add_argument("--out", default="backups", help="Destination directory")
    args = parser.parse_args()

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(args.out)
    database = Path(args.database)
    results: dict = {"timestamp": stamp}

    if database.exists():
        results["database"] = backup_sqlite(database, out / f"mnemora-{stamp}.db")
    elif args.database.startswith("sqlite"):
        raise FileNotFoundError(args.database)
    else:
        results["database"] = {
            "skipped": "Not a SQLite file. Use pg_dump for PostgreSQL (see docs/BACKUP_AND_RECOVERY.md)."
        }

    results["vector_index"] = backup_chroma(Path(args.chroma), out / f"chroma-{stamp}.tar.gz")
    print(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
