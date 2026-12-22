"""AI-API-003 · HTTP 계약 테스트 (명세의 경로·헤더·상태 코드·오류 형식)

실제 LLM·DB 대신 메모리 구현을 넣은 서비스로 바꿔 끼운다.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.learning import get_learning_service
from app.main import app
from app.repositories.learning_context_repository import (
    EvidenceChunk,
    InMemoryLearningContextRepository,
)
from app.services.learning_content_service import LearningContentService

URL = "/internal/ai/v1/subtopic-content-generations"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Source-Attempt-Id": "101"}
BODY = {"subtopicId": "topic-1", "documentIds": ["50"], "conceptRefs": ["concept-1"]}

COMMON = {"concept_refs": ["concept-1"], "note_block_ref": "block-1", "locator_ids": ["loc-1"]}
LLM_OUTPUT = json.dumps({
    "note_blocks": [{"block_ref": "block-1", "type": "QA", "content": "광합성 장소 → 엽록체", "locator_ids": ["loc-1"]}],
    "timer_ox": [{"prompt": "광합성은 핵에서 일어난다.", "answer": False, **COMMON}],
    "multiple_choice": [{"prompt": "광합성 장소는?", **COMMON, "options": [
        {"text": "엽록체", "is_correct": True}, {"text": "핵", "is_correct": False},
        {"text": "액포", "is_correct": False}, {"text": "세포벽", "is_correct": False}]}],
    "subjective": [{"prompt": "엽록체를 정의하세요.", **COMMON, "type": "DEFINITION",
                    "reference_answer": "광합성이 일어나는 세포 소기관이다.",
                    "grading_criteria": "광합성 장소라는 의미 포함", "keywords": ["광합성", "세포 소기관"]}],
}, ensure_ascii=False)


class FakeLlm:
    def __init__(self, output):
        self.output = output

    async def generate(self, prompt: str) -> str:
        if isinstance(self.output, Exception):
            raise self.output
        return self.output


@pytest.fixture
def api(monkeypatch):
    # conftest의 client와 달리 서비스 토큰을 설정한다(토큰이 비면 공통 인증이 503을 낸다).
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")

    def use(output=LLM_OUTPUT):
        contexts = InMemoryLearningContextRepository([EvidenceChunk("50", "loc-1", "p.3", "광합성은 엽록체에서 일어난다.")])
        # O/X 정답 검증 LLM: LLM_OUTPUT의 O/X 문항(정답 X)을 원문이 반박한다고 판정한다.
        verifier = FakeLlm(json.dumps({"results": [{"index": 0, "verdict": "REFUTED"}]}))
        service = LearningContentService(FakeLlm(output), contexts, ox_verifier=verifier)
        app.dependency_overrides[get_learning_service] = lambda: service

    use()
    with TestClient(app) as client:
        client.use_llm_output = use
        yield client
    app.dependency_overrides.pop(get_learning_service, None)


def _error(response):
    body = response.json()
    assert set(body) == {"statusCode", "businessCode", "message"}
    assert body["statusCode"] == response.status_code
    return body["businessCode"]


def test_success_matches_spec(api):
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"subtopicId", "noteChapter", "questions"}
    assert body["noteChapter"]["blocks"][0] == {
        "blockRef": "block-1", "type": "QA", "content": "광합성 장소 → 엽록체",
        "sources": [{"documentId": "50", "locatorId": "loc-1", "locator": "p.3"}],
    }
    questions = body["questions"]
    assert questions["TIMER_OX"][0]["answer"] is False
    assert questions["MULTIPLE_CHOICE"][0]["options"][0] == {"text": "엽록체", "isCorrect": True}
    assert questions["SUBJECTIVE"][0]["gradingData"]["referenceAnswer"] == "광합성이 일어나는 세포 소기관이다."
    assert questions["SUBJECTIVE"][0]["noteBlockRef"] == "block-1"


@pytest.mark.parametrize("body", [
    {},
    {"subtopicId": "topic-1", "documentIds": [], "conceptRefs": ["concept-1"]},
    {"subtopicId": "topic-1", "documentIds": ["50"]},
    {"subtopicId": " ", "documentIds": ["50"], "conceptRefs": ["concept-1"]},
    {"subtopicId": "topic-1", "documentIds": [50], "conceptRefs": ["concept-1"]},
])
def test_invalid_input_is_400(api, body):
    response = api.post(URL, headers=HEADERS, json=body)
    assert response.status_code == 400
    assert _error(response) == "INVALID_INPUT"


@pytest.mark.parametrize(("length", "status"), [(100, 200), (101, 400)])
def test_concept_ref_accepts_longest_saved_concept_key(api, length, status):
    # AI-API-002가 저장하는 개념 키는 최대 100자다. 저장된 개념은 모두 요청할 수 있어야 한다.
    ref = "가" * length
    api.use_llm_output(LLM_OUTPUT.replace("concept-1", ref))
    response = api.post(URL, headers=HEADERS, json=BODY | {"conceptRefs": [ref]})
    assert response.status_code == status


def test_missing_attempt_header_is_400(api):
    response = api.post(URL, headers={"Authorization": f"Bearer {TOKEN}"}, json=BODY)
    assert response.status_code == 400


def test_wrong_token_is_401(api):
    response = api.post(URL, headers=HEADERS | {"Authorization": "Bearer wrong"}, json=BODY)
    assert response.status_code == 401
    assert _error(response) == "SERVICE_AUTH_FAILED"


def test_no_evidence_is_422(api):
    response = api.post(URL, headers=HEADERS, json=BODY | {"documentIds": ["77"]})
    assert response.status_code == 422
    assert _error(response) == "AI_INPUT_UNPROCESSABLE"


def test_llm_failure_is_503(api):
    api.use_llm_output(TimeoutError())
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"


def test_not_configured_server_is_503(api):
    # 실제 서버처럼 저장소가 준비되지 않은 상태(dependency_overrides 제거)
    app.dependency_overrides.pop(get_learning_service, None)
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"


@pytest.mark.parametrize("scenario, status", [
    ("ok", 200), ("blank_heading", 200), ("outside", 422), ("empty", 422), ("db_error", 503), ("bad_index", 422),
])
def test_learning_database_path(api, monkeypatch, scenario, status):
    # 서비스 조립부터 검증한다. 외부 연결과 모델 응답만 대체한다. (AI-API-003)
    app.dependency_overrides.pop(get_learning_service, None)
    driver, pool = MagicMock(), MagicMock()
    session = driver.session.return_value.__aenter__.return_value
    conn = pool.connection.return_value.__aenter__.return_value
    monkeypatch.setattr(app.state, "neo4j", driver)
    monkeypatch.setattr(app.state, "postgres", pool)
    row = {
        "document": "50", "key": "concept-1", "chunks": ["8", "8"], "name": "광합성",
        "definition": "", "confusions": ["핵"], "conditions": [], "exceptions": [],
    }
    graph = MagicMock()
    graph.__aiter__.return_value = [] if scenario == "empty" else [
        row | {"document": "77", "chunks": ["99"]},
        row | {"key": "outside", "chunks": ["100"]},
    ]
    if scenario not in ("outside", "empty"):
        graph.__aiter__.return_value.append(row)
    session.run = AsyncMock(return_value=graph)
    cursor = MagicMock()
    cursor.__aiter__.return_value = [(50, 42, 3, None, None, None, None, "광합성은 핵에서 일어나지 않는다.")]
    if scenario == "blank_heading":
        cursor.__aiter__.return_value = [(50, 42, None, None, None, " ", None, "광합성은 핵에서 일어나지 않는다.")]
    conn.execute = AsyncMock(return_value=cursor)
    if scenario == "db_error":
        conn.execute.side_effect = TimeoutError()

    output = json.loads(LLM_OUTPUT)
    output["multiple_choice"] = output["subjective"] = []
    output["note_blocks"][0]["locator_ids"] = output["timer_ox"][0]["locator_ids"] = ["42"]
    verdict = {"index": False if scenario == "bad_index" else 0, "verdict": "REFUTED"}
    llm = AsyncMock()
    llm.generate.side_effect = [
        json.dumps(output), json.dumps({"results": [verdict]}),
        *[json.dumps({"questions": []}) for _ in range(3)],
    ]
    monkeypatch.setattr(app.state, "llm_client", llm)
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == status
    session.run.assert_awaited_once()
    assert session.run.await_args.kwargs == {"documents": ["50"], "refs": ["concept-1"]}
    if scenario in ("outside", "empty"):
        conn.execute.assert_not_awaited()
    else:
        assert conn.execute.await_args.args[1] == ([50], [8])
        pool.connection.return_value.__aexit__.assert_awaited_once()
    if scenario in ("ok", "blank_heading"):
        location = "p.3" if scenario == "ok" else "원문 위치 42"
        assert response.json()["questions"]["TIMER_OX"][0]["sources"] == [
            {"documentId": "50", "locatorId": "42", "locator": location}
        ]
        assert "광합성은 핵에서 일어나지 않는다." in llm.generate.await_args.args[0]
    elif scenario == "bad_index":
        assert llm.generate.await_count == 5
    else:
        llm.generate.assert_not_awaited()
