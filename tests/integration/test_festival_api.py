"""AI-API-004 · 수확제 콘텐츠 생성 HTTP 계약 및 DB 조립 경로 통합 테스트."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.festival import get_festival_service
from app.main import app
from app.repositories.festival_context_repository import (
    FestivalEvidenceChunk,
    InMemoryFestivalContextRepository,
)
from app.services.festival_content_service import FestivalContentService

URL = "/internal/ai/v1/festival-content-generations"
TOKEN = "test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
BASE_BODY = {"gameId": "game-1", "year": 1, "eventType": "PINPOINT", "subtopicIds": ["topic-1"]}


def _bingo_output() -> str:
    return json.dumps(
        {
            "terms": [
                {"term": f"용어{i}", "definition": f"설명 {i}", "locator_ids": ["loc-1"]}
                for i in range(1, 10)
            ]
        },
        ensure_ascii=False,
    )


def _pinpoint_output() -> str:
    return json.dumps(
        {
            "problems": [
                {
                    "sentences": [
                        {"sentence_id": f"s-{i}-1", "text": f"문장 {i}-1"},
                        {"sentence_id": f"s-{i}-2", "text": f"틀린 문장 {i}-2"},
                        {"sentence_id": f"s-{i}-3", "text": f"문장 {i}-3"},
                    ],
                    "wrong_sentence_id": f"s-{i}-2",
                    "evidences": [
                        {"evidence_id": f"ev-{i}-1", "excerpt": f"근거 발췌 {i}", "locator_ids": ["loc-1"]}
                    ],
                    "correct_evidence_id": f"ev-{i}-1",
                    "explanation": f"정답 해설 {i}",
                }
                for i in range(1, 4)
            ]
        },
        ensure_ascii=False,
    )


def _speed_bell_output() -> str:
    pairs = [
        {"question": f"질문{i}", "answer": f"정답{i}", "is_match": i <= 5, "locator_ids": ["loc-1"]}
        for i in range(1, 11)
    ]
    return json.dumps({"pairs": pairs}, ensure_ascii=False)


def _word_puzzle_output() -> str:
    return json.dumps(
        {
            "problems": [
                {
                    "template": f"[빈칸1]은 [빈칸2]와 관련된다({i}).",
                    "chips": [
                        {"chip_id": "c-1", "text": f"칩A{i}"},
                        {"chip_id": "c-2", "text": f"칩B{i}"},
                        {"chip_id": "c-3", "text": f"오답C{i}"},
                    ],
                    "correct_blank1_chip_id": "c-1",
                    "correct_blank2_chip_id": "c-2",
                    "locator_ids": ["loc-1"],
                }
                for i in range(1, 4)
            ]
        },
        ensure_ascii=False,
    )


class FakeLlm:
    def __init__(self, output):
        self.output = output

    async def generate(self, prompt: str) -> str:
        if isinstance(self.output, Exception):
            raise self.output
        return self.output


@pytest.fixture
def api(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")

    def use(output=_pinpoint_output()):
        repo = InMemoryFestivalContextRepository(
            evidence=[FestivalEvidenceChunk("50", "loc-1", "p.3", "예외 조건에서는 적용되지 않는다.")],
            subtopic_locators={"topic-1": ["loc-1"]},
        )
        service = FestivalContentService(FakeLlm(output), repo)
        app.dependency_overrides[get_festival_service] = lambda: service

    use()
    with TestClient(app) as client:
        client.use_llm_output = use
        yield client
    app.dependency_overrides.pop(get_festival_service, None)


def _error_code(response) -> str:
    body = response.json()
    assert set(body) == {"statusCode", "businessCode", "message"}
    assert body["statusCode"] == response.status_code
    return body["businessCode"]


def test_pinpoint_success_matches_spec(api):
    response = api.post(URL, headers=HEADERS, json=BASE_BODY)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"year", "eventType", "content"}
    assert body["year"] == 1
    assert body["eventType"] == "PINPOINT"
    problems = body["content"]["problems"]
    assert len(problems) == 3
    first = problems[0]
    assert first["wrongSentenceId"] == "s-1-2"
    assert first["correctEvidenceId"] == "ev-1-1"
    assert first["evidences"][0]["sources"] == [{"documentId": "50", "locatorId": "loc-1", "locator": "p.3"}]
    assert first["explanation"] == "정답 해설 1"


def test_speed_bingo_success_matches_spec(api):
    api.use_llm_output(_bingo_output())
    response = api.post(URL, headers=HEADERS, json=BASE_BODY | {"eventType": "SPEED_BINGO"})
    assert response.status_code == 200
    terms = response.json()["content"]["terms"]
    assert len(terms) == 9
    assert set(terms[0]) == {"term", "definition", "sources"}


def test_speed_bell_success_matches_spec(api):
    api.use_llm_output(_speed_bell_output())
    response = api.post(URL, headers=HEADERS, json=BASE_BODY | {"eventType": "SPEED_BELL"})
    assert response.status_code == 200
    pairs = response.json()["content"]["pairs"]
    assert len(pairs) == 10
    assert sum(1 for pair in pairs if pair["isMatch"]) == 5
    assert set(pairs[0]) == {"question", "answer", "isMatch", "sources"}


def test_word_puzzle_success_matches_spec(api):
    api.use_llm_output(_word_puzzle_output())
    response = api.post(URL, headers=HEADERS, json=BASE_BODY | {"eventType": "WORD_PUZZLE"})
    assert response.status_code == 200
    problems = response.json()["content"]["problems"]
    assert len(problems) == 3
    assert problems[0]["correctBlank1ChipId"] == "c-1"
    assert problems[0]["correctBlank2ChipId"] == "c-2"
    assert problems[0]["chips"][0] == {"chipId": "c-1", "text": "칩A1"}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        BASE_BODY | {"year": 0},
        BASE_BODY | {"year": 7},
        BASE_BODY | {"year": True},
        BASE_BODY | {"eventType": "UNKNOWN"},
        BASE_BODY | {"subtopicIds": []},
        BASE_BODY | {"subtopicIds": [" "]},
        BASE_BODY | {"gameId": " "},
    ],
)
def test_invalid_input_is_400(api, payload):
    response = api.post(URL, headers=HEADERS, json=payload)
    assert response.status_code == 400
    assert _error_code(response) == "INVALID_INPUT"


def test_wrong_token_is_401(api):
    response = api.post(URL, headers={"Authorization": "Bearer wrong"}, json=BASE_BODY)
    assert response.status_code == 401
    assert _error_code(response) == "SERVICE_AUTH_FAILED"


def test_missing_auth_header_is_401(api):
    response = api.post(URL, json=BASE_BODY)
    assert response.status_code == 401
    assert _error_code(response) == "SERVICE_AUTH_FAILED"


def test_repeated_format_error_is_503(api):
    api.use_llm_output("not a json")
    response = api.post(URL, headers=HEADERS, json=BASE_BODY)
    assert response.status_code == 503
    assert _error_code(response) == "AI_SERVICE_UNAVAILABLE"


def test_no_evidence_is_422(api):
    response = api.post(URL, headers=HEADERS, json=BASE_BODY | {"subtopicIds": ["topic-missing"]})
    assert response.status_code == 422
    assert _error_code(response) == "AI_INPUT_UNPROCESSABLE"


def test_llm_failure_is_503(api):
    api.use_llm_output(TimeoutError("timeout"))
    response = api.post(URL, headers=HEADERS, json=BASE_BODY)
    assert response.status_code == 503
    assert _error_code(response) == "AI_SERVICE_UNAVAILABLE"


def test_unconfigured_server_is_503(api):
    app.dependency_overrides.pop(get_festival_service, None)
    response = api.post(URL, headers=HEADERS, json=BASE_BODY)
    assert response.status_code == 503
    assert _error_code(response) == "AI_SERVICE_UNAVAILABLE"


def test_unexpected_exception_is_500_without_leaking_detail(api):
    class BrokenService:
        async def generate(self, request):
            raise RuntimeError("secret internal failure")

    app.dependency_overrides[get_festival_service] = lambda: BrokenService()
    response = api.post(URL, headers=HEADERS, json=BASE_BODY)
    assert response.status_code == 500
    assert _error_code(response) == "INTERNAL_SERVER_ERROR"
    assert "secret" not in response.text


def test_database_assembly_path_respects_allowed_subtopics(api, monkeypatch):
    app.dependency_overrides.pop(get_festival_service, None)
    driver, pool = MagicMock(), MagicMock()
    session = driver.session.return_value.__aenter__.return_value
    conn = pool.connection.return_value.__aenter__.return_value
    monkeypatch.setattr(app.state, "neo4j", driver)
    monkeypatch.setattr(app.state, "postgres", pool)

    # 1차 SQL: tbl_subtopic + tbl_subtopic_concept
    subtopic_cursor = MagicMock()
    subtopic_cursor.__aiter__.return_value = [(10, 50, "concept-1")]

    # 2차 SQL: tbl_source_chunk + tbl_source_locator
    evidence_cursor = MagicMock()
    evidence_cursor.__aiter__.return_value = [
        (50, 42, 3, None, None, None, None, "예외 조건에서는 규칙이 적용되지 않는다.")
    ]
    conn.execute = AsyncMock(side_effect=[subtopic_cursor, evidence_cursor])

    graph = MagicMock()
    graph.__aiter__.return_value = [
        {
            "document": "77",
            "key": "concept-1",
            "name": "외부 자료",
            "definition": "차단되어야 함",
            "chunks": ["999"],
            "confusions": [],
            "conditions": [],
            "exceptions": [],
        },
        {
            "document": "50",
            "key": "concept-1",
            "name": "핵심 규칙",
            "definition": "정의",
            "chunks": ["8"],
            "confusions": [],
            "conditions": [],
            "exceptions": ["예외 조건"],
        },
    ]
    session.run = AsyncMock(return_value=graph)

    llm_payload = json.loads(_pinpoint_output())
    for problem in llm_payload["problems"]:
        problem["evidences"][0]["locator_ids"] = ["42"]
    llm = AsyncMock()
    llm.generate.return_value = json.dumps(llm_payload, ensure_ascii=False)
    monkeypatch.setattr(app.state, "llm_client", llm)

    response = api.post(URL, headers=HEADERS, json=BASE_BODY | {"subtopicIds": ["10"]})
    assert response.status_code == 200
    first_source = response.json()["content"]["problems"][0]["evidences"][0]["sources"][0]
    assert first_source == {"documentId": "50", "locatorId": "42", "locator": "p.3"}
    assert "외부 자료" not in llm.generate.await_args.args[0]
    assert pool.connection.return_value.__aexit__.await_count >= 2
