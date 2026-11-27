from pathlib import Path
from importlib import import_module

import pytest
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database.base import Base
from app.database.db import get_db, make_engine
from app.api import chat as chat_api
from app.main import app
from app.security.rate_limit import limiter
import_module("app.models")  # registers every model with Base.metadata


@pytest.fixture(autouse=True)
def temporary_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    database_url = f"sqlite:///{(tmp_path / 'mnemora_test.sqlite3').as_posix()}"
    engine = make_engine(database_url)
    Base.metadata.create_all(engine)
    state = {"database_url": database_url, "engine": engine, "factory": sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )}

    def override_get_db():
        db = state["factory"]()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    # Rate limiting is a deployment concern; individual security tests enable it
    # explicitly with monkeypatch and a cleared store.
    previous_rate_limit = settings.rate_limit_enabled
    settings.rate_limit_enabled = False
    limiter.reset()
    async def do_not_process_background_jobs(_factory=None, **_kwargs):
        return 0

    monkeypatch.setattr(chat_api, "process_pending_jobs", do_not_process_background_jobs)
    monkeypatch.setattr(chat_api, "process_adaptive_jobs", do_not_process_background_jobs)
    monkeypatch.setattr(chat_api, "process_pending_graph_sync", do_not_process_background_jobs)
    yield state
    app.dependency_overrides.pop(get_db, None)
    settings.rate_limit_enabled = previous_rate_limit
    limiter.reset()
    state["engine"].dispose()
