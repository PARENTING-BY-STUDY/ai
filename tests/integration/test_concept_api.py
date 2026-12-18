"""AI-API-002 · HTTP 계약 테스트 (명세의 경로·헤더·상태 코드·오류 형식)

실제 LLM·DB 대신 메모리 구현을 넣은 서비스로 바꿔 끼운다.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.api.v1.concept import get_concept_service
from app.main import app
from app.repositories.chunk_repository import InMemoryChunkRepository, SourceChunk
from app.repositories.concept_graph_repository import InMemoryConceptGraphRepository
from app.services.concept_service import ConceptExtractionService

URL = "/internal/ai/v1/concept-extractions"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Source-Attempt-Id": "101"}

LLM_OUTPUT = json.dumps({
    "concepts": [
        {"name": "광합성", "definition": "빛으로 양분을 만드는 과정", "chunk_ids": ["1"]},
        {"name": "엽록체", "definition": "광합성 장소", "chunk_ids": ["1"]},
    ],
    "relations": [{"type": "PREREQUISITE", "source": "엽록체", "target": "광합성", "chunk_ids": ["1"]}],
}, ensure_ascii=False)


class FakeLlm:
    def __init__(self, output: str):
        self.output = output

    async def generate(self, prompt: str) -> str:
        return self.output


@pytest.fixture
def api(monkeypatch):
    # conftest의 client와 달리 서비스 토큰을 설정한다(토큰이 비면 공통 인증이 503을 낸다).
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")

    def use(output: str = LLM_OUTPUT):
        chunks = InMemoryChunkRepository({"50": [SourceChunk("1", "광합성은 엽록체에서 일어난다.")]})
        service = ConceptExtractionService(FakeLlm(output), chunks, InMemoryConceptGraphRepository())
        app.dependency_overrides[get_concept_service] = lambda: service

    use()
    with TestClient(app) as client:
        client.use_llm_output = use
        yield client
    app.dependency_overrides.pop(get_concept_service, None)


def _error(response):
    body = response.json()
    assert set(body) == {"statusCode", "businessCode", "message"}
    assert body["statusCode"] == response.status_code
    return body["businessCode"]


def test_200_success(api):
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 200
    assert response.json() == {"documentId": "50", "conceptCount": 2, "relationCount": 1}


@pytest.mark.parametrize(
    "headers",
    [{"X-Source-Attempt-Id": "101"}, {"Authorization": "Bearer wrong", "X-Source-Attempt-Id": "101"}],
)
def test_401_auth_failed(api, headers):
    response = api.post(URL, json={"documentId": "50"}, headers=headers)
    assert response.status_code == 401
    assert _error(response) == "SERVICE_AUTH_FAILED"


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        ({}, HEADERS),  # documentId 누락
        ({"documentId": ""}, HEADERS),  # 빈 값
        ({"documentId": 50}, HEADERS),  # 문자열이 아님
        ({"documentId": "50"}, {"Authorization": f"Bearer {TOKEN}"}),  # X-Source-Attempt-Id 누락
        ({"documentId": "50"}, {**HEADERS, "X-Source-Attempt-Id": "  "}),  # 공백 헤더
    ],
)
def test_400_invalid_input(api, body, headers):
    response = api.post(URL, json=body, headers=headers)
    assert response.status_code == 400
    assert _error(response) == "INVALID_INPUT"


def test_404_document_not_found(api):
    response = api.post(URL, json={"documentId": "999"}, headers=HEADERS)
    assert response.status_code == 404
    assert _error(response) == "DOCUMENT_NOT_FOUND"


def test_422_no_concept(api):
    api.use_llm_output(json.dumps({"concepts": []}))
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 422
    assert _error(response) == "AI_INPUT_UNPROCESSABLE"


def test_503_llm_format_error(api):
    api.use_llm_output("개발용 모의 응답입니다.")
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"


def test_503_when_repositories_not_configured(api):
    # 실제 서버처럼 저장소가 연결되지 않은 상태
    app.dependency_overrides.pop(get_concept_service, None)
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"
