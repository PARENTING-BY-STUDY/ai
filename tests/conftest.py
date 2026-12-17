import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "AI_SERVICE_TOKEN", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("FAKE_LLM", "false")
    with TestClient(app) as test_client:
        yield test_client

