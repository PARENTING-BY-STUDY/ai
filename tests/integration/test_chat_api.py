"""AI-API-005 · 요청, 서비스 인증, 응답 및 근거 제한 계약 검증."""

import json
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.chat import get_chat_service
from app.main import app
from app.repositories.chat_context_repository import ChatChunk, GraphFact
from app.services.chat_service import ChatService

URL = "/internal/ai/v1/chat-responses"
TOKEN = "chat-test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
QUESTION = "광합성의 조건은 뭐야?"
CHUNK = ChatChunk("50", "1", "10", "p.3", "광합성에는 빛이 필요하다.")
EXPANDED = ChatChunk("50", "2", "11", "p.4", "빛이 없으면 광합성이 제한된다.")
OUTSIDE = ChatChunk("99", "3", "12", "p.5", "다른 자료의 비공개 원문")


def model_output(outcome="ANSWER", answer="아빠, 빛이 필요해.",
                 citations=None):
    return json.dumps({
        "outcome": outcome, "answer": answer,
        "citations": [{"chunk_id": "1", "quote": "광합성에는 빛이 필요하다."}]
        if citations is None else citations,
    }, ensure_ascii=False)


def study_payload(**updates):
    return {"question": QUESTION, "topicCard": "STUDY", "documentIds": ["50"],
            "emotion": "NEUTRAL", **updates}


def daily_payload(**updates):
    return {"question": "오늘 마을은 어떠니?", "topicCard": "VILLAGE_NEWS",
            "documentIds": [], "emotion": "HAPPY", "gameYear": 2, "gameMonth": 10,
            "recentRecords": [{"type": "QUIZ", "gameYear": 2, "gameMonth": 9,
                               "summary": "과학 퀴즈 완료"}], **updates}


@pytest.fixture
def api(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "false")
    llm = AsyncMock()
    llm.generate.return_value = model_output()
    embedder = AsyncMock()
    embedder.embed_query.return_value = [1.0, 0.0]
    repository = AsyncMock()
    repository.find_similar.return_value = [CHUNK, OUTSIDE]
    repository.find_graph_facts.return_value = [
        GraphFact("50", "HAS_CONDITION", "광합성", "빛", ("2",)),
        GraphFact("99", "CONCEPT", "외부개념", "다른 원문", ("3",)),
    ]
    repository.find_chunks.return_value = [EXPANDED, OUTSIDE]
    service = ChatService(llm, embedder, repository)
    app.dependency_overrides[get_chat_service] = lambda: service
    try:
        with TestClient(app) as client:
            yield client, llm, embedder, repository
    finally:
        app.dependency_overrides.pop(get_chat_service, None)


def post(api, payload, headers=HEADERS):
    return api[0].post(URL, json=payload, headers=headers)


def test_study_searches_allowed_documents_and_returns_actual_chunk_metadata(api):
    client, llm, embedder, repository = api
    response = post(api, study_payload())
    assert response.status_code == 200
    assert response.json() == {"answer": "아빠, 빛이 필요해.", "sources": [{
        "documentId": "50", "chunkId": "1", "locatorId": "10", "locator": "p.3",
    }]}
    embedder.embed_query.assert_awaited_once_with(QUESTION)
    repository.find_similar.assert_awaited_once_with(["50"], [1.0, 0.0], 6)
    repository.find_graph_facts.assert_awaited_once_with(["50"], [CHUNK])
    repository.find_chunks.assert_awaited_once_with(["50"], [("50", "2")])
    prompt = llm.generate.await_args.args[0]
    assert CHUNK.content in prompt and EXPANDED.content in prompt and "HAS_CONDITION" in prompt
    assert OUTSIDE.content not in prompt and "외부개념" not in prompt


def test_cites_graph_expanded_chunk_and_deduplicates(api):
    api[1].generate.return_value = model_output(citations=[
        {"chunk_id": "2", "quote": EXPANDED.content},
        {"chunk_id": "2", "quote": EXPANDED.content},
    ])
    response = post(api, study_payload())
    assert response.status_code == 200
    assert response.json()["sources"] == [{
        "documentId": "50", "chunkId": "2", "locatorId": "11", "locator": "p.4",
    }]


@pytest.mark.parametrize("citation", [
    {"chunk_id": "3", "quote": OUTSIDE.content},
    {"chunk_id": "1", "quote": "원문에 존재하지 않는 인용"},
    {"chunk_id": "999", "quote": CHUNK.content},
    {"chunk_id": "1", "quote": "   "},
])
def test_unverifiable_reference_returns_no_evidence(api, citation):
    api[1].generate.return_value = model_output(citations=[
        {"chunk_id": "1", "quote": CHUNK.content}, citation,
    ])
    response = post(api, study_payload())
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert "모르겠어" in response.json()["answer"]


def test_study_empty_allowlist_never_searches_or_calls_model(api):
    response = post(api, study_payload(documentIds=[]))
    assert response.status_code == 200 and response.json()["sources"] == []
    api[1].generate.assert_not_awaited()
    api[2].embed_query.assert_not_awaited()
    api[3].find_similar.assert_not_awaited()
    api[3].find_graph_facts.assert_not_awaited()


def test_no_matching_chunks_returns_unknown_without_model(api):
    api[3].find_similar.return_value = [OUTSIDE]
    response = post(api, study_payload())
    assert response.status_code == 200 and response.json()["sources"] == []
    api[1].generate.assert_not_awaited()
    api[3].find_graph_facts.assert_not_awaited()


@pytest.mark.parametrize("topic", ["VILLAGE_NEWS", "FRIEND_STORY", "WORRY"])
def test_every_daily_topic_uses_world_and_records_without_search(api, topic):
    api[1].generate.return_value = model_output(answer="마을에서 즐거운 하루를 보냈어.", citations=[])
    response = post(api, daily_payload(topicCard=topic))
    assert response.status_code == 200 and response.json()["sources"] == []
    prompt = api[1].generate.await_args.args[0]
    assert "왕국 변두리" in prompt and "과학 퀴즈 완료" in prompt and '"gameMonth": 10' in prompt
    assert topic in prompt
    api[2].embed_query.assert_not_awaited()
    api[3].find_similar.assert_not_awaited()
    api[3].find_graph_facts.assert_not_awaited()


@pytest.mark.parametrize("emotion,tone", [
    ("DEPRESSED", "위축"), ("ANGRY", "반항"), ("HAPPY", "밝고"), ("NEUTRAL", "평범한"),
])
def test_emotion_applies_to_prompt(api, emotion, tone):
    response = post(api, study_payload(emotion=emotion))
    assert response.status_code == 200
    assert tone in api[1].generate.await_args.args[0]


@pytest.mark.parametrize("question", ["스마트폰을 사 줘", "연애 이야기를 해줘", "폭력적인 이야기를 해줘"])
def test_explicit_forbidden_topics_are_redirected_without_llm(api, question):
    response = post(api, daily_payload(question=question))
    assert response.status_code == 200 and response.json()["sources"] == []
    api[1].generate.assert_not_awaited()
    api[2].embed_query.assert_not_awaited()


@pytest.mark.parametrize("outcome", ["UNKNOWN", "REDIRECT"])
def test_model_declared_unknown_or_forbidden_never_returns_sources(api, outcome):
    api[1].generate.return_value = model_output(outcome=outcome)
    response = post(api, study_payload())
    assert response.status_code == 200 and response.json()["sources"] == []


def test_daily_model_can_run_without_search_dependencies(api):
    app.dependency_overrides[get_chat_service] = lambda: ChatService(api[1], None, None)
    api[1].generate.return_value = model_output(answer="오늘은 마음이 편해.", citations=[])
    assert post(api, daily_payload()).status_code == 200
    response = post(api, study_payload())
    assert response.status_code == 503


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token"}])
def test_service_authentication_required(api, headers):
    response = post(api, study_payload(), headers)
    assert response.status_code == 401
    assert response.json()["businessCode"] == "SERVICE_AUTH_FAILED"
    api[1].generate.assert_not_awaited()


@pytest.mark.parametrize("payload", [
    {"question": QUESTION, "topicCard": "STUDY", "emotion": "NEUTRAL"},
    study_payload(documentIds=None), study_payload(documentIds=[50]), study_payload(documentIds=["050"]),
    study_payload(documentIds=["0"]), study_payload(documentIds=["9223372036854775808"]),
    study_payload(question="  "), study_payload(topicCard="OTHER"), study_payload(emotion="SAD"),
    daily_payload(documentIds=["50"]), daily_payload(gameYear=None), daily_payload(gameMonth=13),
    daily_payload(gameYear="2"), daily_payload(recentRecords=[
        {"type": "QUIZ", "gameYear": 2, "gameMonth": 4, "summary": "학습 완료"}
    ] * 6),
])
def test_invalid_input_is_400_without_model(api, payload):
    response = post(api, payload)
    assert response.status_code == 400
    assert response.json()["businessCode"] == "INVALID_INPUT"
    assert response.json()["fieldErrors"]
    assert all(set(field) == {"field", "reason"} for field in response.json()["fieldErrors"])
    api[1].generate.assert_not_awaited()


def test_normal_korean_question_is_not_confused_with_forbidden_topic(api):
    response = post(api, study_payload(question="광합성을 이해하려면 무엇을 해야하는지 알려줘."))
    assert response.status_code == 200 and response.json()["sources"]
    api[1].generate.assert_awaited_once()


def test_model_unprocessable_is_422(api):
    api[1].generate.return_value = model_output(outcome="UNPROCESSABLE", citations=[])
    response = post(api, study_payload())
    assert response.status_code == 422
    assert response.json()["businessCode"] == "AI_INPUT_UNPROCESSABLE"


@pytest.mark.parametrize("raw", ["", "not json", '{"outcome":"ANSWER","answer":"","citations":[]}'])
def test_invalid_model_response_is_503_without_local_retry(api, raw):
    api[1].generate.return_value = raw
    response = post(api, study_payload())
    assert response.status_code == 503
    assert response.json()["businessCode"] == "AI_SERVICE_UNAVAILABLE"
    assert api[1].generate.await_count == 1


def test_model_and_embedding_outages_are_503_without_retry(api):
    api[1].generate.side_effect = TimeoutError()
    assert post(api, study_payload()).status_code == 503
    assert api[1].generate.await_count == 1
    api[2].embed_query.side_effect = TimeoutError()
    assert post(api, study_payload()).status_code == 503
    assert api[1].generate.await_count == 1


def test_graph_scope_violation_never_expands_foreign_chunks(api):
    api[3].find_graph_facts.return_value = [
        GraphFact("99", "CONCEPT", "잘못된 개념", "외부 자료", ("3",)),
    ]
    response = post(api, study_payload())
    assert response.status_code == 200
    api[3].find_chunks.assert_not_awaited()
    assert "잘못된 개념" not in api[1].generate.await_args.args[0]


@pytest.mark.parametrize("question,content", [
    ("간디의 비폭력 운동은 뭐야?", "간디는 비폭력 저항 운동을 전개했다."),
    ("노트북의 저장 장치 역할은 뭐야?", "노트북의 저장 장치는 데이터를 저장한다."),
])
def test_study_allows_educational_context_with_forbidden_words(api, question, content):
    api[3].find_similar.return_value = [ChatChunk("50", "1", "10", "p.3", content)]
    api[3].find_graph_facts.return_value = []
    api[1].generate.return_value = model_output(
        answer=content, citations=[{"chunk_id": "1", "quote": content}],
    )
    response = post(api, study_payload(question=question))
    assert response.status_code == 200
    assert response.json()["answer"] == content
    assert response.json()["sources"][0]["chunkId"] == "1"
    assert "학습 목적과 원문 근거" in api[1].generate.await_args.args[0]


def test_study_still_honors_model_redirect(api):
    api[1].generate.return_value = model_output(outcome="REDIRECT", citations=[])
    response = post(api, study_payload(question="폭력적인 이야기를 해줘"))
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert "마을" in response.json()["answer"]


def test_citation_ignores_whitespace_and_punctuation(api):
    content = '광합성에는\n“빛”이 필요하다.'
    api[3].find_similar.return_value = [ChatChunk("50", "1", "10", "p.3", content)]
    api[3].find_graph_facts.return_value = []
    api[1].generate.return_value = model_output(citations=[
        {"chunk_id": "1", "quote": '광합성에는 "빛" 이 필요하다!'},
    ])
    response = post(api, study_payload())
    assert response.status_code == 200
    assert response.json()["sources"][0]["chunkId"] == "1"


def test_citation_with_only_punctuation_is_invalid(api):
    api[1].generate.return_value = model_output(citations=[
        {"chunk_id": "1", "quote": " … 、 「 」 "},
    ])
    response = post(api, study_payload())
    assert response.status_code == 200
    assert response.json()["sources"] == []


@pytest.mark.parametrize("missing", [True, False])
def test_absent_or_null_recent_records_are_empty(api, missing):
    payload = daily_payload(recentRecords=None)
    if missing:
        payload.pop("recentRecords")
    api[1].generate.return_value = model_output(citations=[])
    response = post(api, payload)
    assert response.status_code == 200
    assert '"recentRecords": []' in api[1].generate.await_args.args[0]


def test_actual_fake_mode_returns_study_response_without_search(monkeypatch):
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "true")
    monkeypatch.setenv("FAKE_LLM_DELAY_SECONDS", "0")
    with TestClient(app) as client:
        response = client.post(URL, json=study_payload(), headers=HEADERS)
        assert response.status_code == 200
        assert response.json() == {"answer": "개발용 모의 응답입니다.", "sources": []}
        assert client.app.state.embedding_client is None
        empty = client.post(URL, json=study_payload(documentIds=[]), headers=HEADERS)
        assert empty.status_code == 200
        assert empty.json()["sources"] == []
        assert "모르겠어" in empty.json()["answer"]
