"""AI-API-009 · 개념 분석 결과 조회 서비스 단위 테스트 (Neo4j 연결 없음)"""

import asyncio

import pytest
from neo4j.exceptions import ServiceUnavailable, TransientError

from app.repositories.concept_graph_query_repository import ConceptGraphChangedError
from app.schemas.concept_graph import ConceptGraphResponse
from app.services.concept_graph_service import ConceptGraphError, ConceptGraphService


def unit(key, *concept_keys):
    return {"key": key, "title": key, "title_missing": False, "concept_keys": list(concept_keys)}


def candidate(unit_keys, *concept_keys, reason_code="CONCEPT_SHORTAGE"):
    return {"reason_code": reason_code, "unit_keys": unit_keys, "concept_keys": list(concept_keys)}


def make_graph(**changes):
    """정상 결과: 1장(빛, 물)과 2장(확산)을 합치는 제안. changes로 일부만 바꾼다."""
    data = {
        "document_id": "50",
        "source_attempt_id": "101",
        "concepts": [{"key": key, "name": key} for key in ("빛", "물", "확산")],
        "prerequisites": [{"before_key": "빛", "after_key": "물"}],
        # 상하위 1개와 혼동 1개. 두 키 모두 위 concepts에 있어 정상이다. (DOC-011)
        "hierarchies": [{"broader_key": "물", "narrower_key": "확산"}],
        "confusions": [{"first_key": "빛", "second_key": "확산"}],
        "source_units": [unit("unit-1", "빛", "물"), unit("unit-2", "확산"), unit("unit-3")],
        "unit_candidates": [candidate(["unit-1", "unit-2"], "빛", "물", "확산")],
    }
    return ConceptGraphResponse(**(data | changes))


class FakeRepository:
    """정해 둔 결과를 돌려주거나 오류를 내는 가짜 저장소"""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def find_graph(self, document_id):
        if self.error:
            raise self.error
        return self.result


def get_graph(result=None, error=None):
    return asyncio.run(ConceptGraphService(FakeRepository(result, error)).get_graph("50"))


def assert_error(status_code, business_code, result=None, error=None):
    with pytest.raises(ConceptGraphError) as raised:
        get_graph(result, error)
    assert (raised.value.status_code, raised.value.business_code) == (status_code, business_code)


@pytest.mark.parametrize("changes", [{}, {"unit_candidates": []}, {"prerequisites": []},
                                     # 상하위·혼동 관계가 하나도 없는 자료도 정상이다. 오류로 막으면 안 된다.
                                     {"hierarchies": [], "confusions": []}])
def test_valid_graph_is_returned(changes):
    graph = make_graph(**changes)
    assert get_graph(graph) is graph


@pytest.mark.parametrize("graph", [None, make_graph(concepts=[])], ids=["결과 없음", "개념 0개"])
def test_404_without_result(graph):
    assert_error(404, "DOCUMENT_NOT_FOUND", graph)


@pytest.mark.parametrize("rule, changes", [
    ("duplicate_concept", {"concepts": [{"key": key, "name": key} for key in ("빛", "물", "확산", "빛")]}),
    # 단원에 없는 개념
    ("concept_unit_mismatch", {"source_units": [unit("unit-1", "빛", "물"), unit("unit-2")], "unit_candidates": []}),
    # 두 단원에 있는 개념
    ("concept_unit_mismatch", {"source_units": [unit("unit-1", "빛", "물"), unit("unit-2", "물", "확산")]}),
    ("unknown_concept", {"source_units": [unit("unit-1", "빛", "물", "삼투"), unit("unit-2", "확산")]}),
    ("unknown_prerequisite", {"prerequisites": [{"before_key": "빛", "after_key": "삼투"}]}),
    # 상하위·혼동 관계가 concepts에 없는 "삼투"를 가리키는 경우.
    # 잘못된 키가 뒤쪽일 때와 앞쪽일 때를 하나씩 넣어 두 자리를 모두 검사하는지 본다. (DOC-011)
    ("unknown_hierarchy", {"hierarchies": [{"broader_key": "빛", "narrower_key": "삼투"}]}),
    ("unknown_confusion", {"confusions": [{"first_key": "삼투", "second_key": "빛"}]}),
    # 대상 단원 밖의 개념
    ("invalid_candidate", {"unit_candidates": [candidate(["unit-1"], "빛", "확산")]}),
    # 단원 연결이 끊긴 제안
    ("invalid_candidate", {"unit_candidates": [candidate([], "빛", "물")]}),
    # 개념이 없는 제안
    ("invalid_candidate", {"unit_candidates": [candidate(["unit-1"])]}),
    ("overlapping_candidate", {"unit_candidates": [candidate(["unit-1"], "빛", "물"), candidate(["unit-1"], "물")]}),
])
def test_500_when_rule_is_broken(caplog, rule, changes):
    assert_error(500, "INTERNAL_SERVER_ERROR", make_graph(**changes))
    # 규칙 이름과 개수만 기록
    assert f"documentId=50 violations={{'{rule}': 1}}" in caplog.text
    assert not any(key in caplog.text for key in ("빛", "물", "확산", "삼투"))


def test_500_when_saved_format_is_invalid(caplog):
    with pytest.raises(ValueError) as invalid:
        make_graph(unit_candidates=[candidate(["unit-1"], "빛", reason_code="삼투")])
    assert_error(500, "INTERNAL_SERVER_ERROR", error=invalid.value)
    assert "documentId=50 count=1" in caplog.text
    assert "삼투" not in caplog.text


@pytest.mark.parametrize("error", [
    ConceptGraphChangedError(), ServiceUnavailable("연결 실패"), TransientError("일시적 오류"),
], ids=["조회 중 교체", "Neo4j 연결 실패", "Neo4j 일시적 오류"])
def test_503_when_retry_can_help(error):
    assert_error(503, "AI_SERVICE_UNAVAILABLE", error=error)


def test_unexpected_error_is_not_hidden():
    # 라우터에서 500으로 변환
    with pytest.raises(KeyError):
        get_graph(error=KeyError("bug"))