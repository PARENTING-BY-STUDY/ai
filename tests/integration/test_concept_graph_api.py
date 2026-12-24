"""AI-API-009 · HTTP 계약 테스트 (명세의 경로·상태 코드·JSON 필드·오류 형식)

Neo4j 대신 가짜 저장소를 넣는다. 실제 조회는 test_concept_graph_database에서 확인한다.
"""

import pytest
from fastapi.testclient import TestClient

from app.api.v1.concept_graph import get_concept_graph_service
from app.main import app
from app.repositories.concept_graph_query_repository import ConceptGraphChangedError
from app.schemas.concept_graph import ConceptGraphResponse
from app.services.concept_graph_service import ConceptGraphService

URL = "/internal/ai/v1/documents/{}/concept-graph"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}

# backend가 받는 JSON
RESPONSE = {
    "documentId": "50",
    "sourceAttemptId": "101",
    "concepts": [{"key": "빛", "name": "빛"}, {"key": "물", "name": "물"}],
    "prerequisites": [{"beforeKey": "빛", "afterKey": "물"}],
    # 상하위: broaderKey가 더 넓은 개념, 혼동: 방향 없음 (DOC-011)
    # backend가 이 이름 그대로 읽으므로, 필드 이름이 바뀌면 아래 200 테스트가 실패해 알려 준다.
    "hierarchies": [{"broaderKey": "물", "narrowerKey": "빛"}],
    "confusions": [{"firstKey": "물", "secondKey": "빛"}],
    "sourceUnits": [
        {"key": "unit-1", "title": "1장", "titleMissing": False, "conceptKeys": ["빛"]},
        {"key": "unit-2", "title": "제목 없음 2", "titleMissing": True, "conceptKeys": ["물"]},
    ],
    "unitCandidates": [
        {"reasonCode": "CONCEPT_SHORTAGE", "unitKeys": ["unit-1", "unit-2"], "conceptKeys": ["빛", "물"]},
    ],
}

MESSAGES = {
    "INVALID_INPUT": "입력값을 확인해 주세요.",
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "DOCUMENT_NOT_FOUND": "자료를 찾을 수 없습니다.",
    "INTERNAL_SERVER_ERROR": "서버 내부 오류가 발생했습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


class FakeRepository:
    """정해 둔 결과를 돌려주거나 오류를 내는 가짜 저장소"""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.requested = []

    async def find_graph(self, document_id):
        self.requested.append(document_id)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def api(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY", "SOURCE_STORAGE_ROOT"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")

    def use(result=None, error=None):
        repository = FakeRepository(result, error)
        app.dependency_overrides[get_concept_graph_service] = lambda: ConceptGraphService(repository)
        return repository

    with TestClient(app) as client:
        client.use = use
        yield client
    app.dependency_overrides.pop(get_concept_graph_service, None)


def saved_graph(**changes):
    return ConceptGraphResponse.model_validate(RESPONSE | changes)


def assert_error(response, status_code, business_code):
    assert response.status_code == status_code
    assert response.json() == {
        "statusCode": status_code, "businessCode": business_code, "message": MESSAGES[business_code],
    }


def test_200_returns_contract_json(api):
    repository = api.use(saved_graph())
    response = api.get(URL.format(50), headers=HEADERS)
    assert response.status_code == 200
    assert response.json() == RESPONSE
    assert repository.requested == ["50"]


def test_200_keeps_empty_relation_lists(api):
    """관계가 없어도 필드를 빼거나 null로 바꾸지 않고 빈 목록으로 보낸다."""
    # 필드가 사라지면 backend가 null을 받아 반복문에서 오류가 날 수 있어, 빈 목록을 약속으로 정해 둔다.
    api.use(saved_graph(prerequisites=[], hierarchies=[], confusions=[]))
    response = api.get(URL.format(50), headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert (body["prerequisites"], body["hierarchies"], body["confusions"]) == ([], [], [])


@pytest.mark.parametrize("document_id", ["abc", "50a", "-1", "５０", "1" * 19])
def test_400_invalid_document_id(api, document_id):
    repository = api.use(saved_graph())
    assert_error(api.get(URL.format(document_id), headers=HEADERS), 400, "INVALID_INPUT")
    assert repository.requested == []


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token"}], ids=["토큰 없음", "토큰 틀림"])
def test_401_before_query(api, headers):
    repository = api.use(saved_graph())
    assert_error(api.get(URL.format(50), headers=headers), 401, "SERVICE_AUTH_FAILED")
    assert repository.requested == []


def test_404_without_result(api):
    api.use(None)
    assert_error(api.get(URL.format(50), headers=HEADERS), 404, "DOCUMENT_NOT_FOUND")


def test_500_when_result_is_broken(api):
    api.use(saved_graph(sourceUnits=[]))
    assert_error(api.get(URL.format(50), headers=HEADERS), 500, "INTERNAL_SERVER_ERROR")


def test_500_on_unexpected_error(api):
    api.use(error=KeyError("bug"))
    assert_error(api.get(URL.format(50), headers=HEADERS), 500, "INTERNAL_SERVER_ERROR")


def test_503_when_result_is_replaced(api):
    api.use(error=ConceptGraphChangedError())
    assert_error(api.get(URL.format(50), headers=HEADERS), 503, "AI_SERVICE_UNAVAILABLE")


def test_503_without_neo4j_setting(api):
    # 가짜 저장소 없이 실제 조립 경로 사용
    assert_error(api.get(URL.format(50), headers=HEADERS), 503, "AI_SERVICE_UNAVAILABLE")