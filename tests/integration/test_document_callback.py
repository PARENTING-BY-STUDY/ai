"""색인 결과 콜백 및 서버 시작 시 정리 통합 테스트 (AI-API-006)"""

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.v1 import document
from app.core import lifespan
from app.loaders.source_text import SourceLocator, SourceText
from app.main import app
from app.repositories.source_repository import COMPLETED, FAILED, InMemorySourceRepository, ProcessingAttempt
from app.services import document_indexing_service as service_module

URL = "/internal/ai/v1/document-indexing"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Source-Attempt-Id": "101"}
BODY = {"documentId": "50", "fileRef": "a.pdf"}


class FakePool:
    """가짜 DB 연결 풀. 저장소를 메모리 구현으로 바꾸므로 연결은 쓰지 않는다."""

    connection = None

    async def open(self, wait, timeout):
        pass

    async def close(self):
        pass


class FakeEmbedder:
    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[0.1] for _ in texts]


@pytest.fixture
def server(monkeypatch, tmp_path):
    """메모리 저장소로 앱을 켜는 함수와, Spring이 받은 콜백 목록을 준비한다."""
    for name in ("NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("FAKE_LLM", "false")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("SPRING_BASE_URL", "http://spring:8080")
    monkeypatch.setenv("SOURCE_STORAGE_ROOT", str(tmp_path))
    (tmp_path / "a.pdf").write_bytes(b"pdf")
    pages = [SourceText(text="고려", locator=SourceLocator(page_no=1))]
    monkeypatch.setitem(service_module._LOADERS, "PDF", lambda data: pages)

    received = []

    def respond(request):
        received.append(json.loads(request.content))
        return httpx.Response(200, json={"received": True})

    def spring_http(**options):
        return httpx.AsyncClient(transport=httpx.MockTransport(respond), **options)

    monkeypatch.setattr(lifespan, "create_pool", lambda url: FakePool())
    monkeypatch.setattr(lifespan, "AsyncClient", spring_http)

    def start(repo):
        monkeypatch.setattr(lifespan, "DbSourceRepository", lambda connection: repo)
        monkeypatch.setattr(document, "DbSourceRepository", lambda connection: repo)
        return TestClient(app)

    return start, received


def wait_until(condition):
    """백그라운드 작업이 끝날 때까지 최대 2초 기다린다."""
    deadline = time.monotonic() + 2
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


def test_callback_after_indexing(server):
    # 연결 1: 색인이 끝나면 DB에 완료를 기록하고 Spring에 콜백한다.
    start, received = server
    repo = InMemorySourceRepository(file_formats={50: "PDF"})

    with start(repo) as client:
        app.state.embedding_client = FakeEmbedder()
        # 서버가 켜진 뒤 Spring이 새로 만든 작업
        repo.attempts[101] = ProcessingAttempt(source_id=50)
        response = client.post(URL, json=BODY, headers=HEADERS)

    assert response.status_code == 202
    assert repo.attempts[101].status_code == COMPLETED
    assert received == [
        {"callbackId": "101", "documentId": "50", "stage": "INDEXING", "status": "COMPLETED"}
    ]


def test_fail_interrupted_when_server_starts(server):
    # 연결 2: 서버가 켜지면 하다 만 색인을 실패로 기록하고 Spring에 콜백한다.
    start, received = server
    repo = InMemorySourceRepository(attempts={101: ProcessingAttempt(source_id=50)})

    with start(repo):
        wait_until(lambda: received)

    assert (repo.attempts[101].status_code, repo.attempts[101].failure_code) == (FAILED, "AI_SERVICE_UNAVAILABLE")
    assert received == [
        {"callbackId": "101", "documentId": "50", "stage": "INDEXING", "status": "FAILED",
         "failureCode": "AI_SERVICE_UNAVAILABLE"}
    ]


def test_no_callback_client_without_token(client):
    # 연결 3: 서비스 토큰이 없으면 콜백 전송을 준비하지 않고 서버는 켜진다.
    assert app.state.spring_client is None
