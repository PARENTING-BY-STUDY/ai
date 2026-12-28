"""AI-API-002 · HTTP 계약 테스트 (명세의 경로·헤더·상태 코드·오류 형식)

실제 LLM·DB 대신 메모리 구현을 넣은 서비스로 바꿔 끼운다.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.api.v1.concept import get_concept_service
from app.main import app
from app.repositories.chunk_repository import InMemoryChunkRepository, SourceChunk
from app.repositories.concept_graph_repository import InMemoryConceptGraphRepository
from app.repositories.learning_content_repository import InMemoryLearningContentRepository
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


@pytest.fixture
def db_path(api, monkeypatch):
    """실제 API와 저장소를 사용하고 DB 드라이버와 모델만 대체한다."""
    # 기본 api fixture는 메모리 저장소를 쓰는 서비스를 주입한다. 이 설정을 해제해야
    # FastAPI가 get_concept_service를 호출해 실제 PostgreSQL·Neo4j 저장소를 조립한다.
    app.dependency_overrides.pop(get_concept_service, None)
    # monkeypatch가 이 테스트 동안만 앱의 공용 객체를 교체하고 테스트가 끝나면 원래대로 복원한다.
    # 일반 호출은 MagicMock으로, await로 결과를 기다리는 호출은 AsyncMock으로 흉내 낸다.
    pool, driver, llm = MagicMock(), MagicMock(), AsyncMock()
    monkeypatch.setattr(app.state, "postgres", pool)
    monkeypatch.setattr(app.state, "neo4j", driver)
    monkeypatch.setattr(app.state, "llm_client", llm)
    # async with pool.connection() as conn에서 conn에 들어가는 값이 __aenter__의 반환값이다.
    # 같은 방식으로 Neo4j 세션도 준비해 실제 DB에 접속하지 않고 호출 내용을 검사한다.
    conn = pool.connection.return_value.__aenter__.return_value
    conn.transaction = MagicMock()
    session = driver.session.return_value.__aenter__.return_value
    tx = AsyncMock()

    async def write(callback, graph):
        # 드라이버가 하듯이 저장소의 _replace를 실행하되 tx.run은 쿼리와 인수만 기록한다.
        # 이 테스트로는 실제 Cypher 실행 결과나 DB 롤백 동작까지 확인할 수 없다.
        await callback(tx, graph)

    session.execute_write = AsyncMock(side_effect=write)
    cursor = MagicMock()
    cursor.fetchone = AsyncMock(return_value=(1,))
    # 조회 행은 (청크 ID, 본문, 원문 위치 제목)이다. PDF는 제목이 없어 None이다.
    cursor.fetchall = AsyncMock(return_value=[(1, "광합성은 엽록체에서 일어난다.", None)])
    conn.execute = AsyncMock(return_value=cursor)
    llm.generate.return_value = LLM_OUTPUT
    return api, conn, session, tx, llm


# 같은 테스트를 자료 없음, 청크 없음, 공백뿐인 청크 순으로 세 번 실행한다.
@pytest.mark.parametrize(("rows", "status"), [([], 404), ([(None, None, None)], 422), ([(1, " ", None)], 422)])
def test_missing_source_or_chunks_skips_model_and_graph(db_path, rows, status):
    api, conn, session, _, llm = db_path
    conn.execute.return_value.fetchall.return_value = rows
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == status
    # execute의 첫 인수는 SQL, 두 번째는 조회할 자료 번호다. 근거가 없으면 모델과 저장 단계는 건너뛴다.
    assert conn.execute.await_args.args[1] == (50,)
    llm.generate.assert_not_awaited()
    session.execute_write.assert_not_awaited()


@pytest.mark.parametrize("attempt", ["101", "bad", "9223372036854775808"])
def test_invalid_or_inactive_attempt_never_writes(db_path, attempt):
    api, conn, session, _, _ = db_path
    conn.execute.return_value.fetchone.return_value = None
    headers = {**HEADERS, "X-Source-Attempt-Id": attempt}
    response = api.post(URL, json={"documentId": "50"}, headers=headers)
    assert response.status_code == 400 and _error(response) == "INVALID_INPUT"
    session.execute_write.assert_not_awaited()


def test_one_concept_is_saved_without_forcing_a_candidate(db_path):
    api, conn, session, tx, llm = db_path
    llm.generate.return_value = json.dumps({"concepts": json.loads(LLM_OUTPUT)["concepts"][:1]})
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 200 and response.json()["conceptCount"] == 1
    assert conn.execute.await_args.args[1] == (50, 101)
    session.execute_write.assert_awaited_once()
    assert not any("CREATE (d)-[:HAS_UNIT_CANDIDATE]" in call.args[0] for call in tx.run.await_args_list)


@pytest.mark.parametrize("failure", ["read", "guard", "write"])
def test_database_failure_returns_503(db_path, failure):
    api, conn, session, tx, llm = db_path
    if failure == "read":
        conn.execute.side_effect = TimeoutError()
    elif failure == "guard":
        conn.execute.return_value.fetchone.side_effect = TimeoutError()
    else:
        # 기존 개념 정리 후 단원 정리 쿼리에서 실패하는 상황이다.
        tx.run.side_effect = [None, TimeoutError()]
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 503
    assert _error(response) == "AI_SERVICE_UNAVAILABLE"
    if failure == "read":
        llm.generate.assert_not_awaited()
    if failure != "write":
        session.execute_write.assert_not_awaited()
    else:
        session.execute_write.assert_awaited_once()


def test_concept_extraction_to_learning(db_path, monkeypatch):
    # 이 예제에서 자료 번호는 50, 청크 번호는 1, 원문 위치 번호는 42, 화면에 보일 쪽수는 3이다.
    # 서로 다른 숫자를 써야 청크 번호를 원문 위치 번호로 잘못 넘기는 오류도 잡을 수 있다.
    api, conn, session, tx, llm = db_path
    output = json.loads(LLM_OUTPUT)
    output["rules"] = [
        {"concept": "광합성", "kind": "CONDITION", "text": "빛이 필요하다", "chunk_ids": ["1"]}
    ]
    llm.generate.return_value = json.dumps(output)
    response = api.post(URL, json={"documentId": "50"}, headers=HEADERS)
    assert response.status_code == 200
    session.execute_write.assert_awaited_once()
    # 이 예제는 개념 정리(자료 잠금), 단원 정리, 개념, 관계 한 종류, 조건 한 종류, 원 단원 순으로 여섯 번 호출된다.
    # 청크가 하나뿐이라 원 단원도 하나이고 개념이 2개라서 분할·통합 후보는 없다. 각 호출의 실제 인수를 꺼낸다.
    reset, reset_units, nodes, links, rules, units = tx.run.await_args_list
    assert reset_units.kwargs == {"document": "50"}
    assert reset.kwargs == {"document": "50", "attempt": "101"}
    assert units.kwargs["rows"] == [{
        "key": "unit-1", "order": 1, "title": "제목 없음 1", "titleMissing": True, "duplicateTitle": False,
        "boundaryUncertain": True, "chunks": ["1"], "concepts": ["엽록체", "광합성"],
    }]  # 엽록체가 광합성의 선행 개념이라 원문 순서보다 앞에 온다.
    assert all(call.kwargs["document"] == "50" for call in tx.run.await_args_list)
    assert "PREREQUISITE_OF" in links.args[0]
    assert "HAS_CONDITION" in rules.args[0]
    assert rules.kwargs["rows"][0]["chunks"] == ["1"]

    # AI-API-002의 HTTP 응답에는 개념 목록이 없다. 대신 저장 쿼리에 넘긴 키와 청크 번호로
    # AI-API-003이 Neo4j에서 읽어 올 행을 구성한다. __aiter__는 async for에서 한 행씩 제공한다.
    node = next(item for item in nodes.kwargs["rows"] if item["key"] == "광합성")
    graph_result = MagicMock()
    graph_result.__aiter__.return_value = [{
        **node, "document": nodes.kwargs["document"], "confusions": [],
        "conditions": [rules.kwargs["rows"][0]["text"]], "exceptions": [],
    }]
    session.run = AsyncMock(return_value=graph_result)
    conn.execute.return_value.__aiter__.return_value = [
        (50, 42, 3, None, None, None, None, "광합성은 엽록체에서 일어난다.")
    ]
    # 콘텐츠 생성이 끝나면 Spring에 알림을 보낸다. 테스트에서는 실제로 보내지 않도록 가짜로 바꾼다. (AI-API-006)
    monkeypatch.setattr(app.state, "spring_client", AsyncMock())
    # 첫 호출은 노트와 문항을 생성한다. 두 번째 호출은 O/X 문장을 원문이 뒷받침하는지 판정한다.
    llm.generate.side_effect = [
        json.dumps({
            "note_blocks": [{"block_ref": "b1", "type": "QA", "content": "장소 → 엽록체", "locator_ids": ["42"]}],
            "timer_ox": [{"prompt": f"광합성은 엽록체에서 일어난다. {no}", "answer": True,
                          "concept_refs": [node["key"]], "note_block_ref": "b1", "locator_ids": ["42"]}
                         for no in range(3)],
        }),
        json.dumps({"results": [{"index": no, "verdict": "SUPPORTED"} for no in range(3)]}),
    ]
    results = InMemoryLearningContentRepository(concepts=[node["key"]])
    monkeypatch.setattr("app.api.v1.learning.DbLearningContentRepository", lambda connection: results)
    result = api.post("/internal/ai/v1/subtopic-content-generations", headers=HEADERS, json={
        "documentIds": ["50"], "subtopicId": "1", "conceptRefs": [node["key"]],
    })
    assert result.status_code == 202
    # 조회에는 자료 50과 청크 1을 사용하지만, 최종 문항의 출처는 원문 위치 42와 p.3이어야 한다.
    assert conn.execute.await_args.args[1] == ([50], [1])
    question = results.contents[1].questions.timer_ox[0]
    assert question.concept_refs == ["광합성"]
    source = question.sources[0]
    assert (source.document_id, source.locator_id, source.locator) == ("50", "42", "p.3")
