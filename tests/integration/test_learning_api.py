"""AI-API-003 · HTTP 계약 테스트 (명세의 경로·헤더·상태 코드·오류 형식)

실제 LLM·DB 대신 메모리 구현을 넣은 worker로 바꿔 끼운다.
TestClient는 응답 뒤 백그라운드 작업까지 마친 다음 돌아온다.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.learning import get_learning_worker
from app.main import app
from app.repositories.learning_content_repository import InMemoryLearningContentRepository
from app.repositories.learning_context_repository import (
    EvidenceChunk,
    InMemoryLearningContextRepository,
)
from app.repositories.source_repository import COMPLETED, FAILED, PROCESSING
from app.services.learning_content_service import LearningContentService
from app.workers.learning_content_worker import LearningContentWorker

URL = "/internal/ai/v1/subtopic-content-generations"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-Source-Attempt-Id": "101"}
BODY = {"subtopicId": "1", "documentIds": ["50"], "conceptRefs": ["concept-1"]}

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

    def use(output=LLM_OUTPUT, **options):
        results = InMemoryLearningContentRepository(**options)
        contexts = InMemoryLearningContextRepository([EvidenceChunk("50", "loc-1", "p.3", "광합성은 엽록체에서 일어난다.")])
        # O/X 정답 검증 LLM: LLM_OUTPUT의 O/X 문항(정답 X)을 원문이 반박한다고 판정한다.
        verifier = FakeLlm(json.dumps({"results": [{"index": 0, "verdict": "REFUTED"}]}))
        service = LearningContentService(FakeLlm(output), contexts, results, ox_verifier=verifier)
        app.dependency_overrides[get_learning_worker] = lambda: LearningContentWorker(service, results)
        return results

    with TestClient(app) as client:
        client.use = use
        yield client
    app.dependency_overrides.pop(get_learning_worker, None)


def _error(response):
    body = response.json()
    assert set(body) == {"statusCode", "businessCode", "message"}
    assert body["statusCode"] == response.status_code
    return body["businessCode"]


def test_202_and_save_in_background(api):
    results = api.use()
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 202
    assert response.json() == {"subtopicId": "1"}
    assert results.status == COMPLETED
    content = results.contents[1]
    assert content.note_chapter.blocks[0].sources[0].locator_id == "loc-1"
    assert content.questions.timer_ox[0].answer is False
    assert content.questions.subjective[0].note_block_ref == "block-1"


def test_attempt_completes_only_after_last_subtopic(api):
    # 처리 시도는 자료 전체가 함께 쓴다. 첫 소주제에서 완료하면 나머지를 저장할 수 없다.
    results = api.use(subtopics=(1, 2))
    api.post(URL, headers=HEADERS, json=BODY)
    assert (results.status, results.contents[2]) == (PROCESSING, None)
    api.post(URL, headers=HEADERS, json=BODY | {"subtopicId": "2"})
    assert results.status == COMPLETED


@pytest.mark.parametrize("body", [
    {},
    {"subtopicId": "1", "documentIds": [], "conceptRefs": ["concept-1"]},
    {"subtopicId": "1", "documentIds": ["50"]},
    {"subtopicId": "topic-1", "documentIds": ["50"], "conceptRefs": ["concept-1"]},
    {"subtopicId": "1", "documentIds": [50], "conceptRefs": ["concept-1"]},
])
def test_invalid_input_is_400(api, body):
    api.use()
    response = api.post(URL, headers=HEADERS, json=body)
    assert response.status_code == 400
    assert _error(response) == "INVALID_INPUT"


@pytest.mark.parametrize(("length", "status"), [(100, 202), (101, 400)])
def test_concept_ref_accepts_longest_saved_concept_key(api, length, status):
    # AI-API-002가 저장하는 개념 키는 최대 100자다. 저장된 개념은 모두 요청할 수 있어야 한다.
    ref = "가" * length
    api.use(LLM_OUTPUT.replace("concept-1", ref), concepts=(ref,))
    response = api.post(URL, headers=HEADERS, json=BODY | {"conceptRefs": [ref]})
    assert response.status_code == status


@pytest.mark.parametrize("attempt", [{}, {"X-Source-Attempt-Id": "abc"}])
def test_invalid_attempt_header_is_400(api, attempt):
    api.use()
    response = api.post(URL, headers={"Authorization": f"Bearer {TOKEN}"} | attempt, json=BODY)
    assert response.status_code == 400


def test_wrong_token_is_401(api):
    api.use()
    response = api.post(URL, headers=HEADERS | {"Authorization": "Bearer wrong"}, json=BODY)
    assert response.status_code == 401
    assert _error(response) == "SERVICE_AUTH_FAILED"


@pytest.mark.parametrize(("options", "body"), [
    ({"status": COMPLETED}, {}),
    ({"attempt_id": 102}, {}),
    ({}, {"subtopicId": "9"}),
    ({}, {"documentIds": ["77"]}),
    ({}, {"conceptRefs": ["concept-1", "outside"]}),
], ids=["finished-attempt", "other-attempt", "unknown-subtopic", "other-document", "unregistered-concept"])
def test_mismatched_request_is_rejected_before_accept(api, options, body):
    results = api.use(**options)
    response = api.post(URL, headers=HEADERS, json=BODY | body)
    assert response.status_code == 400
    assert _error(response) == "INVALID_INPUT"
    assert results.contents[1] is None


def test_llm_failure_is_recorded_after_202(api):
    results = api.use(TimeoutError())
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 202
    assert (results.status, results.failure[0]) == (FAILED, "AI_SERVICE_UNAVAILABLE")


def test_unexpected_accept_error_is_500(api, monkeypatch):
    api.use()
    monkeypatch.setattr(LearningContentService, "validate_request", AsyncMock(side_effect=TypeError("버그")))
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 500
    assert _error(response) == "INTERNAL_SERVER_ERROR"


def test_not_configured_server_is_503(api):
    # 실제 서버처럼 저장소가 준비되지 않은 상태(dependency_overrides 제거)
    app.dependency_overrides.pop(get_learning_worker, None)
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"


@pytest.mark.parametrize("scenario, failure", [
    ("ok", None), ("blank_heading", None), ("outside", "AI_INPUT_UNPROCESSABLE"),
    ("empty", "AI_INPUT_UNPROCESSABLE"), ("db_error", "AI_SERVICE_UNAVAILABLE"),
    ("bad_index", "AI_INPUT_UNPROCESSABLE"),
])
def test_learning_database_path(api, monkeypatch, scenario, failure):
    # 서비스 조립부터 검증한다. 외부 연결과 모델 응답만 대체한다. (AI-API-003)
    app.dependency_overrides.pop(get_learning_worker, None)
    # 저장 SQL은 실제 DB 테스트에서 확인하므로 여기서는 조회 경로만 실제 구현을 쓴다.
    results = InMemoryLearningContentRepository()
    monkeypatch.setattr("app.api.v1.learning.DbLearningContentRepository", lambda connection: results)
    driver, pool = MagicMock(), MagicMock()
    session = driver.session.return_value.__aenter__.return_value
    conn = pool.connection.return_value.__aenter__.return_value
    monkeypatch.setattr(app.state, "neo4j", driver)
    monkeypatch.setattr(app.state, "postgres", pool)
    # 실제 전송기를 두면 localhost로 알림을 보내고 재전송까지 기다리므로 가짜로 바꾼다. (AI-API-006)
    spring = AsyncMock()
    monkeypatch.setattr(app.state, "spring_client", spring)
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
    paths = MagicMock()
    paths.__aiter__.return_value = []
    # 개념 정보 조회 다음의 두 번째 조회는 심화 문제용 개념 경로다. 결과가 없어도 기본 문제는 저장한다.
    session.run = AsyncMock(side_effect=[graph, paths])
    cursor = MagicMock()
    cursor.__aiter__.return_value = [(50, 42, 3, None, None, None, None, "광합성은 핵에서 일어나지 않는다.")]
    if scenario == "blank_heading":
        cursor.__aiter__.return_value = [(50, 42, None, None, None, " ", None, "광합성은 핵에서 일어나지 않는다.")]
    conn.execute = AsyncMock(return_value=cursor)
    if scenario == "db_error":
        conn.execute.side_effect = TimeoutError()

    output = json.loads(LLM_OUTPUT)
    output["multiple_choice"] = output["subjective"] = []
    output["timer_ox"] = [output["timer_ox"][0] | {"prompt": f"광합성은 핵에서 일어난다. {no}"} for no in range(3)]
    output["note_blocks"][0]["locator_ids"] = ["42"]
    for question in output["timer_ox"]:
        question["locator_ids"] = ["42"]
    verdicts = [
        {"index": False if scenario == "bad_index" else no, "verdict": "REFUTED"} for no in range(3)
    ]
    llm = AsyncMock()
    llm.generate.side_effect = [
        json.dumps(output), json.dumps({"results": verdicts}),
        *[json.dumps({"questions": []}) for _ in range(4)],
    ]
    monkeypatch.setattr(app.state, "llm_client", llm)
    response = api.post(URL, headers=HEADERS, json=BODY)
    assert response.status_code == 202
    assert (results.failure and results.failure[0]) == failure
    # 서버가 만들어 둔 전송기로 결과를 한 번 알린다. 실패했을 때만 실패 코드를 함께 보낸다.
    spring.send_result.assert_awaited_once_with(
        "CONTENT_GENERATION", "50", "101", FAILED if failure else COMPLETED, failure
    )
    assert session.run.await_count == (2 if scenario in ("ok", "blank_heading") else 1)
    assert all(call.kwargs == {"documents": ["50"], "refs": ["concept-1"]} for call in session.run.await_args_list)
    if scenario in ("outside", "empty"):
        conn.execute.assert_not_awaited()
    else:
        assert conn.execute.await_args.args[1] == ([50], [8])
        pool.connection.return_value.__aexit__.assert_awaited_once()
    if scenario in ("ok", "blank_heading"):
        location = "p.3" if scenario == "ok" else "원문 위치 42"
        source = results.contents[1].questions.timer_ox[0].sources[0]
        assert (source.document_id, source.locator_id, source.locator) == ("50", "42", location)
        assert "광합성은 핵에서 일어나지 않는다." in llm.generate.await_args.args[0]
    elif scenario == "bad_index":
        assert llm.generate.await_count == 5
    else:
        llm.generate.assert_not_awaited()
