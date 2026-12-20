"""AI-API-001 · HTTP 계약 테스트 (명세의 경로·헤더·상태 코드·오류 형식)

실제 DB·임베딩 대신 메모리 저장소와 가짜 임베더를 넣은 worker로 바꿔 끼운다.
TestClient는 응답 뒤 백그라운드 작업까지 마친 다음 돌아온다.
"""

import pytest
from fastapi.testclient import TestClient

from app.api.v1.document import get_document_indexing_worker
from app.loaders.file_storage import FileStorage
from app.loaders.source_text import SourceLocator, SourceText
from app.main import app
from app.repositories.source_repository import COMPLETED, FAILED, InMemorySourceRepository, ProcessingAttempt
from app.services import document_indexing_service as service_module
from app.services.document_indexing_service import DocumentIndexingService
from app.workers.document_indexing_worker import DocumentIndexingWorker

URL = "/internal/ai/v1/document-indexing"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Source-Attempt-Id": "101"}
BODY = {"documentId": "50", "fileRef": "a.pdf"}


class FakeEmbedder:
    def __init__(self, fail: bool = False):
        self.fail = fail

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise ConnectionError("임베딩 서버 응답 없음")
        return [[0.1] for _ in texts]


@pytest.fixture
def api(monkeypatch, tmp_path):
    # 서비스 토큰을 설정한다(토큰이 비면 공통 인증이 503을 낸다).
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY", "SOURCE_STORAGE_ROOT"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")
    # PDF 추출은 가짜로 바꾼다. 실제 추출은 test_pdf_loader에서 확인한다.
    pages = [SourceText(text="고려", locator=SourceLocator(page_no=1))]
    monkeypatch.setitem(service_module._LOADERS, "PDF", lambda data: pages)
    (tmp_path / "a.pdf").write_bytes(b"pdf")

    def use(file_format="PDF", attempt=None, embedder=None):
        repo = InMemorySourceRepository(
            file_formats={50: file_format},
            attempts={101: attempt or ProcessingAttempt(source_id=50)},
        )
        service = DocumentIndexingService(repo, FileStorage(tmp_path), embedder or FakeEmbedder())
        app.dependency_overrides[get_document_indexing_worker] = lambda: DocumentIndexingWorker(service, repo)
        return repo

    with TestClient(app) as client:
        client.use = use
        yield client
    app.dependency_overrides.pop(get_document_indexing_worker, None)


def _error(response):
    body = response.json()
    assert set(body) == {"statusCode", "businessCode", "message"}
    assert body["statusCode"] == response.status_code
    return body["businessCode"]


# ---------- 정상 (2개) ----------

def test_202_and_index_in_background(api):
    # 정상 1: 202로 접수하고, 응답 뒤 청크 저장과 완료 기록까지 한다.
    repo = api.use()

    response = api.post(URL, json=BODY, headers=HEADERS)

    assert response.status_code == 202
    assert response.json() == {"documentId": "50"}
    assert repo.attempts[101].status_code == COMPLETED
    assert len(repo.chunks[50]) == 1


def test_202_even_if_background_fails(api):
    # 정상 2: 접수 뒤 실패는 응답이 아니라 실패 기록으로 남는다. (콜백으로 전달)
    repo = api.use(embedder=FakeEmbedder(fail=True))

    response = api.post(URL, json=BODY, headers=HEADERS)

    assert response.status_code == 202
    assert (repo.attempts[101].status_code, repo.attempts[101].failure_code) == (FAILED, "AI_SERVICE_UNAVAILABLE")


# ---------- 인증·입력 (2개) ----------

@pytest.mark.parametrize(
    "headers",
    [{"X-Source-Attempt-Id": "101"}, {"Authorization": "Bearer wrong", "X-Source-Attempt-Id": "101"}],
    ids=["no-token", "wrong-token"],
)
def test_401_auth_failed(api, headers):
    api.use()
    response = api.post(URL, json=BODY, headers=headers)
    assert response.status_code == 401
    assert _error(response) == "SERVICE_AUTH_FAILED"


@pytest.mark.parametrize(
    ("body", "headers", "field"),
    [
        ({"fileRef": "a.pdf"}, HEADERS, "documentId"),
        ({"documentId": "50a", "fileRef": "a.pdf"}, HEADERS, "documentId"),
        ({"documentId": "50", "fileRef": "  "}, HEADERS, "fileRef"),
        (BODY, {"Authorization": f"Bearer {TOKEN}"}, "X-Source-Attempt-Id"),
        (BODY, {**HEADERS, "X-Source-Attempt-Id": "abc"}, "X-Source-Attempt-Id"),
    ],
    ids=["no-document-id", "document-id-not-number", "blank-file-ref", "no-attempt-header", "attempt-not-number"],
)
def test_400_invalid_input(api, caplog, body, headers, field):
    # 입력 오류는 400. 로그에는 칸 이름만 남고 값은 남지 않는다.
    api.use()
    response = api.post(URL, json=body, headers=headers)
    assert response.status_code == 400
    assert _error(response) == "INVALID_INPUT"
    assert field in caplog.text
    assert "50a" not in caplog.text and "abc" not in caplog.text


# ---------- 접수 전 거절 (3개) ----------

@pytest.mark.parametrize(
    ("options", "status_code", "business_code"),
    [
        ({"attempt": ProcessingAttempt(source_id=50, status_code=COMPLETED)}, 400, "INVALID_INPUT"),
        ({"file_format": "TXT"}, 422, "AI_INPUT_UNPROCESSABLE"),
    ],
    ids=["finished-attempt", "unsupported-format"],
)
def test_rejected_before_accept(api, options, status_code, business_code):
    repo = api.use(**options)
    response = api.post(URL, json=BODY, headers=HEADERS)
    assert response.status_code == status_code
    assert _error(response) == business_code
    assert 50 not in repo.chunks


def test_404_document_not_found(api):
    api.use()
    response = api.post(URL, json={"documentId": "999", "fileRef": "a.pdf"}, headers=HEADERS)
    assert response.status_code == 404
    assert _error(response) == "DOCUMENT_NOT_FOUND"


def test_503_when_not_configured(api):
    # 실제 서버처럼 DB·임베딩·공유 폴더가 설정되지 않은 상태
    app.dependency_overrides.pop(get_document_indexing_worker, None)
    response = api.post(URL, json=BODY, headers=HEADERS)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"


# ---------- 예상하지 못한 오류 (1개) ----------

def test_500_unexpected_error(api, monkeypatch):
    api.use()

    async def buggy(*args):
        raise TypeError("버그")

    monkeypatch.setattr(DocumentIndexingService, "validate_request", buggy)
    response = api.post(URL, json=BODY, headers=HEADERS)
    assert response.status_code == 500
    assert _error(response) == "INTERNAL_SERVER_ERROR"
