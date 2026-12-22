"""AI-API-002 · LLM 출력 파싱과 검증 규칙 테스트 (외부 호출 없음)"""

import json

import pytest

from app.ontology.concept_graph import MAX_CONCEPT_KEY_LENGTH, RelationType, RuleKind, concept_key
from app.schemas.concept import ConceptExtractionRequest, LlmExtractionOutput
from app.validators.concept_validator import (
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


@pytest.mark.parametrize(
    "bad",
    [
        {"concepts": [{"name": "가" * 101, "chunk_ids": ["102"]}]},  # 너무 긴 이름
        {"concepts": ["객체가 아닌 값"]},
        {"relations": [{"type": "CAUSES", "source": "a", "target": "b", "chunk_ids": ["101"]}]},
        {"rules": [{"concept": "광합성", "kind": "CONDITION", "text": None, "chunk_ids": ["101"]}]},
    ],
)
def test_parse_drops_only_malformed_item(bad):
    good = {"name": "광합성", "definition": "정의", "chunk_ids": ["101"]}
    data = {**bad, "concepts": [good, *bad.get("concepts", [])]}
    output = parse_llm_output(json.dumps(data, ensure_ascii=False))
    assert [c.name for c in output.concepts] == ["광합성"]
    assert output.relations == [] and output.rules == []
    assert output.malformed_count == 1
    # 버린 항목은 저장 결과의 버린 항목 수에도 더해진다.
    assert build_concept_graph("50", "attempt-1", [output], {"101"}).dropped == 1


def test_parse_accepts_null_definition_chunk_ids_and_lists():
    output = parse_llm_output(
        '{"concepts": [{"name": "광합성", "definition": null, "chunk_ids": ["101"]},'
        ' {"name": "엽록체", "chunk_ids": null}], "relations": null, "rules": null}'
    )
    assert output.malformed_count == 0
    assert output.concepts[0].definition == ""
    # 근거가 null인 개념은 근거 없는 개념과 같으므로 저장 단계에서 버린다.
    graph = build_concept_graph("50", "attempt-1", [output], {"101"}).graph
    assert [c.name for c in graph.concepts] == ["광합성"]


@pytest.mark.parametrize("raw", ['{"concepts": {}}', '{"concepts": [{"name": ""}], "rules": ['
                                 '{"concept": "a", "kind": "CONDITION", "text": "b", "chunk_ids": ["1"]}]}'])
def test_parse_rejects_wrong_list_or_all_malformed_concepts(raw):
    with pytest.raises(LlmOutputFormatError):
        parse_llm_output(raw)


# ---------- 내용 검증·병합 ----------


def _build(*payloads: dict, allowed=("101", "102", "103")):
    outputs = [LlmExtractionOutput.model_validate(p) for p in payloads]
    return build_concept_graph("50", "attempt-1", outputs, set(allowed))


def test_build_graph_from_valid_output():
    result = build_concept_graph("50", "attempt-1", [parse_llm_output(VALID_JSON)], {"101", "102"})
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


def test_concept_with_key_longer_than_limit_is_dropped():
    # "㍿"는 정규화하면 네 글자가 된다. 이름은 100자 이하여도 키는 AI-API-003이 받는 길이를 넘는다.
    result = _build({"concepts": [
        {"name": "㍿" * 30, "chunk_ids": ["101"]},
        {"name": "a" * MAX_CONCEPT_KEY_LENGTH, "chunk_ids": ["101"]},
    ]})
    assert [len(c.key) for c in result.graph.concepts] == [MAX_CONCEPT_KEY_LENGTH]
    assert result.dropped == 1
