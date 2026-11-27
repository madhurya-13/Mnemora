# Backup and Recovery

MNEMORA stores two kinds of durable state:

1. **Relational data** — `memory_agent.db` (SQLite) or a PostgreSQL database: users, sessions,
   conversations, messages, memories, history, conflicts, graph, agent plans/executions, workflows,
   evaluation runs.
2. **Vector index** — `chroma_db/` (Chroma persistent directory).

The relational database is authoritative. The vector index is derived and can be rebuilt from
approved memories, so a lost index is recoverable; a lost database is not.

## 1. Back up the database

### SQLite (default)

Use the online backup API, which is safe while the app is running:

```bash
python scripts/backup_database.py --out backups
# -> backups/mnemora-20261124T120000Z.db  (plus sha256, table count, integrity_check=ok)
```

Or manually:

```bash
sqlite3 backend/memory_agent.db ".backup 'backups/mnemora.db'"
sqlite3 backups/mnemora.db "PRAGMA integrity_check;"
```

Do **not** copy the `.db` file with `cp` while the server is writing; a hot copy can be torn.

In Docker the database lives on the `mnemora_data` volume at `/data/mnemora.db`:

```bash
docker compose exec backend python -c "import sqlite3;sqlite3.connect('/data/mnemora.db').execute(\"VACUUM INTO '/data/backup.db'\")"
docker compose cp backend:/data/backup.db ./backups/mnemora-$(date +%Y%m%d).db
```

### PostgreSQL (if `DATABASE_URL` starts with `postgresql`)

```bash
pg_dump --format=custom --file=backups/mnemora-$(date +%Y%m%d).dump "$DATABASE_URL"
pg_restore --list backups/mnemora-*.dump | head   # verify readable
```

## 2. Back up vector storage

```bash
python scripts/backup_database.py --chroma backend/chroma_db --out backups
# -> backups/chroma-<timestamp>.tar.gz
```

With Docker:

```bash
docker compose exec backend tar czf /data/chroma-backup.tar.gz -C /data chroma
docker compose cp backend:/data/chroma-backup.tar.gz ./backups/
```

The archive includes Chroma's SQLite metadata and segment files. Stop writes (or accept a
point-in-time archive) for a strictly consistent copy; for a hot copy, prefer rebuilding the index
instead.

## 3. Restore the database

SQLite:

```bash
# stop the backend first
cp backups/mnemora-20261124T120000Z.db backend/memory_agent.db
sqlite3 backend/memory_agent.db "PRAGMA integrity_check; PRAGMA foreign_key_check;"
```

PostgreSQL:

```bash
pg_restore --clean --if-exists --no-owner --dbname "$DATABASE_URL" backups/mnemora-YYYYMMDD.dump
```

In Docker, stop the stack, copy the file into the volume, then start:

```bash
docker compose down
docker run --rm -v mnemora_mnemora_data:/data -v "$PWD/backups:/backup" alpine \
  sh -c "cp /backup/mnemora-20261124T120000Z.db /data/mnemora.db"
docker compose up -d
```

`backend/alembic/versions/0007_*.py` is additive; restoring an older database and starting the
container runs `alembic upgrade head` automatically, which adds the missing columns/tables without
touching existing rows.

## 4. Restore vector storage

```bash
docker compose down
docker run --rm -v mnemora_mnemora_data:/data -v "$PWD/backups:/backup" alpine \
  sh -c "rm -rf /data/chroma && tar xzf /backup/chroma-20261124T120000Z.tar.gz -C /data"
docker compose up -d
```

If the archive is stale or from a different embedding provider, **do not restore it**. Start with an
empty `chroma_db` and rebuild (next section), because embedding spaces are incompatible.

## 5. Verify restored data

1. `GET /api/v1/system/health` → `database: healthy`, `vector_store: healthy`.
2. `GET /api/v1/system/status` → memory counts match the pre-backup numbers
   (`total`, `approved`, `pending_review`).
3. `GET /api/v1/system/index/consistency` → `status: consistent` (or a small, explainable delta).
4. Log in with a pre-backup account; open `/memory` and confirm memories and history.
5. Run one search and confirm the expected memory is returned.

## 6. Migration failures

- Alembic is linear (`0001` → `0007`). Before upgrading: take a backup, stop writes.
- The container runs `alembic upgrade head` at start. If it fails, the process exits non-zero and
  the app does not start — this is intentional, so a half-migrated schema never serves traffic.
- Diagnose with `alembic current` and `alembic history --verbose`.
- **Rollback:** `alembic downgrade -1` works for revision 0007 on SQLite (batch mode drops the new
  user columns and the two evaluation tables). If a downgrade is unsafe or blocked, restore the
  pre-upgrade backup instead; that is the supported rollback for production.
- Never edit an applied migration file. Add a new revision.

## 7. Recovering from indexing inconsistencies

Symptoms: a newly approved memory never appears in search; `/status` reports
`approved_but_unsynced > 0`; `/system/index/consistency` lists missing, orphaned or stale vectors.

1. Inspect:
   ```bash
   curl -s "$API/api/v1/system/index/consistency" -H "Cookie: $SESSION" | jq
   ```
2. Repair the caller's index:
   ```bash
   curl -s -X POST "$API/api/v1/system/index/reconcile" -H "Cookie: $SESSION" -H 'Content-Type: application/json' -d '{}' | jq
   ```
   This enqueues missing upserts, removes orphaned vectors, reprocesses the outbox, and returns
   counts of each action. It is idempotent.
3. Re-check consistency. If embeddings are not configured, the vector store is intentionally not
   populated and consistency reports the pending state instead of failing.
4. Full rebuild (last resort, requires embeddings configured):
   ```bash
   # stop the backend, move the index aside, start it
   mv backend/chroma_db backend/chroma_db.bak
   # re-approve/trigger indexing via the memory pipeline, or POST reconcile after start
   ```
   Existing approved memories are re-embedded through the normal pipeline; keep the backup until
   verification passes.

## 8. Backup schedule and retention (recommendation)

| Item | Frequency | Retention |
| --- | --- | --- |
| SQLite `.backup` / `pg_dump` | daily (cron) + before every upgrade | 14 daily, 8 weekly |
| Chroma archive | weekly, and before changing the embedding provider | 4 |
| Verification | after each backup (`integrity_check`, restore to temp and query) | — |

Example cron entry (Linux host):

```cron
0 3 * * * cd /srv/mnemora && python scripts/backup_database.py --out /srv/backups >> /var/log/mnemora-backup.log 2>&1
```

Store backups outside the application volume and, for real deployments, off the host (object storage
with versioning). Backups contain personal memories: encrypt at rest and restrict access. There is
no automatic backup scheduler in the application itself.
