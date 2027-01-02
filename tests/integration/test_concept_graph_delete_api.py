"""개념 그래프 삭제 HTTP 계약 테스트. 실제 삭제는 test_concept_graph_delete_database에서 확인한다."""

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from app.api.v1.concept_graph import get_concept_graph_delete_service
from app.main import app
from app.services.concept_graph_delete_service import ConceptGraphDeleteService

URL = "/internal/ai/v1/documents/{}/concept-graph"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


class FakeRepository:
    """요청받은 자료 번호를 기록하거나 오류를 내는 가짜 저장소"""

    def __init__(self, error=None):
        self.error = error
        self.deleted = []

    async def delete_document_graph(self, document_id):
        if self.error:
            raise self.error
        self.deleted.append(document_id)


@pytest.fixture
def api(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY", "SOURCE_STORAGE_ROOT"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")

    def use(error=None):
        repository = FakeRepository(error)
        app.dependency_overrides[get_concept_graph_delete_service] = lambda: ConceptGraphDeleteService(repository)
        return repository

    with TestClient(app) as client:
        client.use = use
        yield client
    app.dependency_overrides.pop(get_concept_graph_delete_service, None)


def assert_error(response, status_code, business_code):
    body = response.json()
    assert (response.status_code, body["statusCode"], body["businessCode"]) == (
        status_code, status_code, business_code,
    )


def test_delete_returns_204_without_body(api):
    repository = api.use()

    response = api.delete(URL.format("50"), headers=HEADERS)

    assert (response.status_code, response.content) == (204, b"")
    assert repository.deleted == ["50"]


def test_delete_requires_service_token(api):
    repository = api.use()

    assert_error(api.delete(URL.format("50")), 401, "SERVICE_AUTH_FAILED")
    assert repository.deleted == []


@pytest.mark.parametrize("document_id", ["abc", "-1", "1234567890123456789"])
def test_delete_rejects_invalid_document_id(api, document_id):
    repository = api.use()

    assert_error(api.delete(URL.format(document_id), headers=HEADERS), 400, "INVALID_INPUT")
    assert repository.deleted == []


def test_delete_returns_503_when_neo4j_fails(api):
    api.use(error=ServiceUnavailable("연결 실패"))

    assert_error(api.delete(URL.format("50"), headers=HEADERS), 503, "AI_SERVICE_UNAVAILABLE")


def test_delete_returns_503_without_neo4j_setting(api):
    assert_error(api.delete(URL.format("50"), headers=HEADERS), 503, "AI_SERVICE_UNAVAILABLE")


def test_delete_hides_unexpected_error(api):
    api.use(error=RuntimeError("내부 정보"))

    response = api.delete(URL.format("50"), headers=HEADERS)

    assert_error(response, 500, "INTERNAL_SERVER_ERROR")
    assert "내부 정보" not in response.text
