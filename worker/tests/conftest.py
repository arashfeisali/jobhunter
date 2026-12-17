"""Tests run against a real Postgres. Set TEST_DATABASE_URL to an empty database you can drop tables in."""
import os, pathlib, sys
import pytest

os.environ.setdefault("LLM_MOCK", "1")
os.environ["SCHEDULER"] = "0"
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:5433/jh_test")
os.environ["CV_SEED"] = str(pathlib.Path(__file__).resolve().parents[2] / "profile" / "master_cv.example.md")
os.environ.update(PANEL_USER="u", PANEL_PASS="p", WORKER_TOKEN="t")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from app import db, pipeline, settings  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    db.q("DROP TABLE IF EXISTS contacts, documents, jobs, sources, profile, settings, blocked, runs, llm_usage CASCADE")
    settings._cache["v"] = None
    pipeline.startup()
    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app, headers={"X-Token": "t"}) as c:
        yield c
