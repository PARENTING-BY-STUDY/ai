"""AI-API-002 · LLM 출력 형식·내용 검증

두 단계로 나눈다.
1. parse_llm_output(): 문자열 → LlmExtractionOutput. 형식이 틀린 항목은 그 항목만 버린다.
   JSON이 아니거나 쓸 수 있는 항목이 없으면 LlmOutputFormatError. 서비스는 이 오류를 받으면 LLM에 다시 요청한다.
2. build_concept_graph(): 여러 번의 LLM 출력(청크 묶음별)을 하나로 합치고, 저장하면 안 되는 항목을 버린다.
   - 입력에 없는 청크 ID를 근거로 댄 경우 그 ID는 버리고, 근거가 하나도 안 남은 항목은 통째로 버린다.
   - 존재하지 않는 개념을 가리키는 관계·조건, 자기 자신과의 관계, 중복은 버린다.
   - 선행·상하위 관계가 양방향(A→B, B→A)으로 모두 나오면 모순이므로 나중 것을 버린다.
   항목을 버리는 것은 오류가 아니다. 개념이 하나도 남지 않을 때만 서비스가 422로 응답한다.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import ValidationError

from app.ontology.concept_graph import (
    MAX_CONCEPT_KEY_LENGTH,
    ConceptGraph,
    ConceptNode,
    ConceptRelation,
    ConceptRule,
    concept_key,
)
from app.schemas.concept import LlmConcept, LlmExtractionOutput, LlmRelation, LlmRule

# 정의가 너무 길면 저장·표시 부담이 커서 자른다. (LLM이 문단 전체를 복사하는 경우 대비)
MAX_DEFINITION_LENGTH = 500

# ```json ... ``` 코드 블록. 프롬프트에서 금지해도 모델이 붙일 때가 있다.
_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


# 항목 단위로 읽는 목록. sections는 보조 정보라 스키마에서 따로 느슨하게 받는다.
_ITEM_MODELS = {"concepts": LlmConcept, "relations": LlmRelation, "rules": LlmRule}


class LlmOutputFormatError(ValueError):
    """LLM 응답이 약속한 JSON 형식이 아님. 원문은 사용자 자료가 섞여 있을 수 있어 메시지에 넣지 않는다."""


def parse_llm_output(raw: str) -> LlmExtractionOutput:
    text = raw.strip()
    fenced = _CODE_FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    elif not text.startswith("{"):
        # "다음은 결과입니다: { ... }"처럼 앞뒤에 설명이 붙은 경우 가장 바깥 중괄호만 꺼낸다.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise LlmOutputFormatError("JSON 객체를 찾을 수 없습니다.")
        text = text[start : end + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise LlmOutputFormatError("JSON 파싱에 실패했습니다.") from error
    if not isinstance(data, dict):
        raise LlmOutputFormatError("JSON 최상위가 객체가 아닙니다.")

    # 항목 하나가 틀렸다고 묶음 전체를 버리면 정상 개념까지 잃고 503이 된다. 읽지 못한 항목만 버린다.
    items: dict[str, list] = {}
    bad_fields: list[str] = []
    for name, model in _ITEM_MODELS.items():
        values = data.get(name)
        if values is None:
            values = []
        if not isinstance(values, list):
            raise LlmOutputFormatError(f"출력 형식이 맞지 않습니다: {[name]}")
        items[name] = []
        for index, value in enumerate(values):
            try:
                items[name].append(model.model_validate(value))
            except ValidationError as error:
                # 오류 위치(필드 경로)만 남기고 입력값은 남기지 않는다.
                bad_fields += [".".join(map(str, (name, index, *e["loc"]))) for e in error.errors()]
        # 개념을 보냈는데 모두 읽지 못했다면 관계만 남아도 쓸 수 없으므로 다시 요청한다.
        if name == "concepts" and values and not items[name]:
            raise LlmOutputFormatError(f"출력 형식이 맞지 않습니다: {bad_fields}")
    if bad_fields and not any(items.values()):
        raise LlmOutputFormatError(f"출력 형식이 맞지 않습니다: {bad_fields}")

    output = LlmExtractionOutput.model_validate({**data, **items})
    output._malformed_count = sum(len(data.get(name) or []) - len(items[name]) for name in _ITEM_MODELS)
    return output


@dataclass(frozen=True)
class GraphBuildResult:
    graph: ConceptGraph
    # 검증에서 버린 항목 수. 프롬프트 품질을 확인하는 로그용이다.
    dropped: int


def _valid_ids(ids: Iterable[str], allowed: set[str]) -> tuple[str, ...]:
    """허용된 청크 ID만 남기고, 처음 나온 순서를 유지한 채 중복을 없앤다."""
    return tuple(dict.fromkeys(i.strip() for i in ids if i.strip() in allowed))


def build_concept_graph(
    document_id: str,
    source_attempt_id: str,
    outputs: Iterable[LlmExtractionOutput],
    allowed_chunk_ids: set[str],
) -> GraphBuildResult:
    outputs = list(outputs)
    dropped = sum(output.malformed_count for output in outputs)

    # ---------- 1) 개념: 같은 키는 하나로 합친다 ----------
    # 청크 묶음이 여러 개면 같은 개념이 여러 번 나온다. 이름·정의는 처음 것을 쓰고 근거는 합친다.
    names: dict[str, str] = {}
    definitions: dict[str, str] = {}
    evidence: dict[str, list[str]] = {}
    for output in outputs:
        for concept in output.concepts:
            key = concept_key(concept.name)
            ids = _valid_ids(concept.chunk_ids, allowed_chunk_ids)
            # NFKC 정규화로 이름보다 키가 길어질 수 있어 키 길이를 따로 확인한다.
            if not key or len(key) > MAX_CONCEPT_KEY_LENGTH or not ids:
                dropped += 1
                continue
            names.setdefault(key, concept.name.strip())
            if not definitions.get(key) and concept.definition:
                definitions[key] = concept.definition[:MAX_DEFINITION_LENGTH]
            evidence.setdefault(key, []).extend(ids)

    concepts = tuple(
        ConceptNode(
            key=key,
            name=names[key],
            definition=definitions.get(key, ""),
            chunk_ids=tuple(dict.fromkeys(evidence[key])),
        )
        for key in names
    )

    # ---------- 2) 관계 ----------
    relations: dict[tuple, ConceptRelation] = {}
    for output in outputs:
        for relation in output.relations:
            source, target = concept_key(relation.source), concept_key(relation.target)
            ids = _valid_ids(relation.chunk_ids, allowed_chunk_ids)
            if source not in names or target not in names or source == target or not ids:
                dropped += 1
                continue
            if relation.type.symmetric:
                # 혼동 관계는 방향이 없으므로 키 순서로 정렬해 (A,B)와 (B,A)를 같은 관계로 본다.
                source, target = sorted((source, target))
            elif (relation.type, target, source) in relations:
                # 선행·상하위가 반대 방향으로 이미 있으면 모순이다. 먼저 나온 것을 남긴다.
                dropped += 1
                continue
            identity = (relation.type, source, target)
            if identity in relations:
                # 중복이면 근거만 합친다.
                old = relations[identity]
                relations[identity] = ConceptRelation(
                    old.type, source, target, tuple(dict.fromkeys(old.chunk_ids + ids))
                )
                continue
            relations[identity] = ConceptRelation(relation.type, source, target, ids)

    # ---------- 3) 적용 조건·예외 ----------
    rules: dict[tuple, ConceptRule] = {}
    for output in outputs:
        for rule in output.rules:
            concept = concept_key(rule.concept)
            ids = _valid_ids(rule.chunk_ids, allowed_chunk_ids)
            if concept not in names or not ids:
                dropped += 1
                continue
            identity = (concept, rule.kind, concept_key(rule.text))
            if identity in rules:
                dropped += 1
                continue
            rules[identity] = ConceptRule(concept, rule.kind, rule.text, ids)

    graph = ConceptGraph(
        document_id=document_id,
        source_attempt_id=source_attempt_id,
        concepts=concepts,
        relations=tuple(relations.values()),
        rules=tuple(rules.values()),
    )
    return GraphBuildResult(graph=graph, dropped=dropped)
