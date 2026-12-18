"""AI-API-002 · LLM 출력 파싱과 검증 규칙 테스트 (외부 호출 없음)"""

import pytest

from app.ontology.concept_graph import RelationType, RuleKind, concept_key
from app.schemas.concept import ConceptExtractionRequest, LlmExtractionOutput
from app.validators.concept_validator import (
    ExtractionBatch,
    LlmOutputFormatError,
    build_concept_graph,
    parse_llm_output,
)

VALID_JSON = """{
  "concepts": [
    {"name": "광합성", "definition": "빛으로 포도당을 만드는 과정", "chunk_ids": ["101"]},
    {"name": "엽록체", "definition": "광합성이 일어나는 곳", "chunk_ids": [102]}
  ],
  "relations": [{"type": "PREREQUISITE", "source": "엽록체", "target": "광합성", "chunk_ids": ["101"]}],
  "rules": [{"concept": "광합성", "kind": "CONDITION", "text": "빛이 있어야 한다", "chunk_ids": ["101"]}]
}"""


# ---------- 요청 스키마 ----------


def test_request_uses_camel_case_and_rejects_blank():
    assert ConceptExtractionRequest.model_validate({"documentId": " 50 "}).document_id == "50"
    with pytest.raises(ValueError):
        ConceptExtractionRequest.model_validate({"documentId": "   "})
    # 명세상 문자열이므로 숫자는 받지 않는다.
    with pytest.raises(ValueError):
        ConceptExtractionRequest.model_validate({"documentId": 50})


# ---------- 파싱 ----------


def test_parse_valid_json_and_number_chunk_ids():
    output = parse_llm_output(VALID_JSON)
    assert [c.name for c in output.concepts] == ["광합성", "엽록체"]
    # 숫자로 온 청크 ID는 문자열로 바뀐다.
    assert output.concepts[1].chunk_ids == ["102"]
    assert output.relations[0].type is RelationType.PREREQUISITE


@pytest.mark.parametrize("wrap", ["```json\n{}\n```", "```\n{}\n```", "결과입니다:\n{}\n끝"])
def test_parse_strips_code_fence_and_surrounding_text(wrap):
    output = parse_llm_output(wrap.replace("{}", VALID_JSON))
    assert len(output.concepts) == 2


@pytest.mark.parametrize(
    "raw",
    [
        "개발용 모의 응답입니다.",  # FAKE_LLM 모드 응답처럼 JSON이 아예 없는 경우
        "{ concepts: [ }",  # 깨진 JSON
        '{"concepts": [{"name": "", "chunk_ids": ["1"]}]}',  # 빈 이름
        '{"relations": [{"type": "CAUSES", "source": "a", "target": "b"}]}',  # 정의되지 않은 관계 유형
    ],
)
def test_parse_rejects_invalid_format(raw):
    with pytest.raises(LlmOutputFormatError):
        parse_llm_output(raw)


def test_parse_error_message_does_not_include_source_text():
    # 오류 메시지에 사용자 원문이 섞이면 로그로 새어 나갈 수 있다.
    with pytest.raises(LlmOutputFormatError) as error:
        parse_llm_output('{"concepts": [{"name": "", "definition": "비밀 원문", "chunk_ids": []}]}')
    assert "비밀 원문" not in str(error.value)


# ---------- 내용 검증·병합 ----------


def _build(*payloads: dict, allowed=("101", "102", "103")):
    # 묶음 하나가 allowed 청크를 모두 읽은 것으로 본다. 묶음이 여러 개인 경우는 _build_batches를 쓴다.
    return _build_batches(*[(p, allowed) for p in payloads])


def _build_batches(*batches: tuple[dict, tuple[str, ...]]):
    """(LLM 출력, 그 호출에 보낸 청크 ID들) 묶음 목록으로 그래프를 만든다."""
    return build_concept_graph("50", "attempt-1", [
        ExtractionBatch(LlmExtractionOutput.model_validate(payload), frozenset(ids)) for payload, ids in batches
    ])


def test_build_graph_from_valid_output():
    batch = ExtractionBatch(parse_llm_output(VALID_JSON), frozenset({"101", "102"}))
    result = build_concept_graph("50", "attempt-1", [batch])
    graph = result.graph
    assert (graph.concept_count, graph.relation_count, len(graph.rules)) == (2, 1, 1)
    assert graph.relations[0].source == "엽록체" and graph.relations[0].target == "광합성"
    assert graph.rules[0].kind is RuleKind.CONDITION
    assert result.dropped == 0


def test_drop_items_without_valid_evidence():
    result = _build({
        "concepts": [
            {"name": "A", "chunk_ids": ["101", "999"]},  # 999는 입력에 없는 ID → ID만 버림
            {"name": "B", "chunk_ids": ["999"]},  # 근거가 다 사라짐 → 개념 버림
            {"name": "C", "chunk_ids": []},  # 근거 없음 → 개념 버림
        ],
    })
    assert [c.name for c in result.graph.concepts] == ["A"]
    assert result.graph.concepts[0].chunk_ids == ("101",)
    assert result.dropped == 2


def test_drop_relations_to_unknown_or_same_concept():
    result = _build({
        "concepts": [{"name": "A", "chunk_ids": ["101"]}, {"name": "B", "chunk_ids": ["101"]}],
        "relations": [
            {"type": "PREREQUISITE", "source": "A", "target": "없는개념", "chunk_ids": ["101"]},
            {"type": "HIERARCHY", "source": "A", "target": "A", "chunk_ids": ["101"]},  # 자기 참조
            {"type": "HIERARCHY", "source": "A", "target": "B", "chunk_ids": ["999"]},  # 근거 없음
            {"type": "HIERARCHY", "source": "A", "target": "B", "chunk_ids": ["102"]},
        ],
        "rules": [{"concept": "없는개념", "kind": "EXCEPTION", "text": "x", "chunk_ids": ["101"]}],
    })
    assert result.graph.relation_count == 1
    assert result.graph.rules == ()
    assert result.dropped == 4


def test_confusion_is_symmetric_and_contradiction_is_dropped():
    result = _build({
        "concepts": [{"name": "A", "chunk_ids": ["101"]}, {"name": "B", "chunk_ids": ["101"]}],
        "relations": [
            {"type": "CONFUSION", "source": "B", "target": "A", "chunk_ids": ["101"]},
            {"type": "CONFUSION", "source": "A", "target": "B", "chunk_ids": ["102"]},  # 같은 관계 → 근거 합침
            {"type": "PREREQUISITE", "source": "A", "target": "B", "chunk_ids": ["101"]},
            {"type": "PREREQUISITE", "source": "B", "target": "A", "chunk_ids": ["101"]},  # 모순 → 버림
        ],
    })
    confusion = [r for r in result.graph.relations if r.type is RelationType.CONFUSION]
    assert len(confusion) == 1
    assert (confusion[0].source, confusion[0].target) == ("a", "b")
    assert confusion[0].chunk_ids == ("101", "102")
    assert result.graph.relation_count == 2


def test_merge_same_concept_across_batches():
    # 청크 묶음 두 개에서 같은 개념이 이름 표기만 다르게 나온 경우
    result = _build(
        {"concepts": [{"name": "광합성", "definition": "", "chunk_ids": ["101"]}]},
        {"concepts": [{"name": " 광합성 ", "definition": "정의", "chunk_ids": ["103"]}]},
    )
    (concept,) = result.graph.concepts
    assert concept.key == concept_key("광합성")
    assert concept.definition == "정의"  # 앞 묶음의 정의가 비어 있으면 뒤 묶음 정의를 쓴다.
    assert concept.chunk_ids == ("101", "103")


def test_evidence_from_other_batch_is_not_accepted():
    # 묶음 1은 청크 101만 읽었다. 그런데 묶음 2의 청크 102를 출처로 적었다 → 그 ID는 버린다. (리뷰 지적)
    result = _build_batches(
        ({"concepts": [{"name": "얼음", "chunk_ids": ["101", "102"]}]}, ("101",)),
        ({"concepts": [{"name": "달", "chunk_ids": ["102"]}]}, ("102",)),
    )
    ice, moon = result.graph.concepts
    assert ice.chunk_ids == ("101",)
    assert moon.chunk_ids == ("102",)


def test_drop_item_whose_only_evidence_is_from_other_batch():
    result = _build_batches(
        ({"concepts": [{"name": "얼음", "chunk_ids": ["102"]}]}, ("101",)),  # 읽지 않은 청크만 근거로 댐
        ({"concepts": [{"name": "달", "chunk_ids": ["102"]}]}, ("102",)),
    )
    assert [c.name for c in result.graph.concepts] == ["달"]
    assert result.dropped == 1


def test_relation_and_rule_evidence_is_limited_to_own_batch():
    # 관계·조건이 다른 묶음의 개념을 가리키는 것은 허용하지만, 근거는 자기 묶음 청크만 인정한다.
    result = _build_batches(
        ({"concepts": [{"name": "A", "chunk_ids": ["101"]}, {"name": "B", "chunk_ids": ["101"]}]}, ("101",)),
        ({
            "relations": [
                {"type": "HIERARCHY", "source": "A", "target": "B", "chunk_ids": ["102", "101"]},
                {"type": "CONFUSION", "source": "A", "target": "B", "chunk_ids": ["101"]},  # 102 묶음이 101을 안 읽음
            ],
            "rules": [{"concept": "A", "kind": "EXCEPTION", "text": "예외", "chunk_ids": ["101"]}],
        }, ("102",)),
    )
    assert result.graph.relation_count == 1
    assert result.graph.relations[0].chunk_ids == ("102",)
    assert result.graph.rules == ()
    assert result.dropped == 2
