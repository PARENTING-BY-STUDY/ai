"""AI-API-002 · 개념 그래프(Neo4j) 도메인 모델

LLM 출력은 검증(app/validators/concept_validator.py)을 통과한 뒤 이 모듈의 모델로 바뀌고,
저장소(app/repositories/concept_graph_repository.py)는 이 모델만 받아 저장한다.
즉 LLM이 만든 원본 JSON이 그대로 DB에 들어가는 경로는 없다.

Neo4j에 저장할 그래프 모양(실제 Neo4j 저장소 구현 시 기준):

    (:Document {documentId, sourceAttemptId})
        -[:HAS_CONCEPT]->(:Concept {documentId, key, name, definition})
    (:Concept)-[:EVIDENCED_BY]->(:Chunk {chunkId})          원문 근거 위치 추적
    (:Concept)-[:PREREQUISITE_OF {chunkIds}]->(:Concept)    선행: 출발 개념을 먼저 알아야 도착 개념을 이해
    (:Concept)-[:BROADER_THAN {chunkIds}]->(:Concept)       상하위: 출발 개념이 상위(더 넓은) 개념
    (:Concept)-[:CONFUSED_WITH {chunkIds}]->(:Concept)      혼동: 방향 없음, 저장은 key 오름차순 한 방향
    (:Concept)-[:HAS_CONDITION]->(:Rule {kind, text, chunkIds})   적용 조건
    (:Concept)-[:HAS_EXCEPTION]->(:Rule {kind, text, chunkIds})   예외

원 단원과 분할·통합 후보(제안 단계, Spring이 최종 확정 · DOC-API-013):

    (:Document)-[:HAS_SOURCE_UNIT]->(:SourceUnit {documentId, unitKey, order, title, titleMissing,
                                                  duplicateTitle, boundaryUncertain, chunkIds, conceptKeys})
    (:Document)-[:HAS_UNIT_CANDIDATE]->(:UnitCandidate {documentId, candidateKey, kind, order, part,
                                                        partCount, reasonCode, reason, chunkIds})
    (:UnitCandidate)-[:TARGETS]->(:SourceUnit)              SPLIT은 1개, MERGE는 2개 이상
    (:UnitCandidate)-[:COVERS {order}]->(:Concept)           제안 소주제가 덮는 개념과 학습 순서

개념은 공통 자료(documentId) 단위로 구분한다. 서로 다른 자료에 같은 이름의 개념이 있어도
노드를 합치지 않는다. 자료별 허용 범위(Spring이 허용한 자료 ID)로 그래프 탐색을 제한하기 위해서다.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # 원 단원·후보 모듈이 이 모듈의 concept_key와 개념 모델을 쓰므로 실행 시 순환 import를 피한다.
    from app.ontology.source_units import SourceUnit
    from app.ontology.unit_candidates import UnitCandidate


class RelationType(StrEnum):
    """개념과 개념 사이의 관계 유형. 값은 LLM 출력 JSON의 type 값과 같다."""

    # 선행 관계: source를 먼저 알아야 target을 이해할 수 있다.
    PREREQUISITE = "PREREQUISITE"
    # 상하위 관계: source가 target을 포함하는 상위 개념이다.
    HIERARCHY = "HIERARCHY"
    # 혼동 관계: 학습자가 두 개념을 헷갈리기 쉽다. 방향이 없다.
    CONFUSION = "CONFUSION"

    @property
    def neo4j_type(self) -> str:
        """Neo4j 관계 타입 이름. Cypher에 파라미터로 넣을 수 없으므로 이 고정 값만 사용한다."""
        return _NEO4J_RELATION_TYPES[self]

    @property
    def symmetric(self) -> bool:
        """방향이 없는 관계인지 여부. 혼동 관계만 해당한다."""
        return self is RelationType.CONFUSION


_NEO4J_RELATION_TYPES = {
    RelationType.PREREQUISITE: "PREREQUISITE_OF",
    RelationType.HIERARCHY: "BROADER_THAN",
    RelationType.CONFUSION: "CONFUSED_WITH",
}


class RuleKind(StrEnum):
    """개념에 붙는 적용 조건·예외의 종류."""

    # 개념이 성립하거나 적용되는 조건 (예: "분모가 0이 아닐 때")
    CONDITION = "CONDITION"
    # 일반 규칙이 적용되지 않는 예외 (예: "불규칙 동사는 -ed를 붙이지 않는다")
    EXCEPTION = "EXCEPTION"

    @property
    def neo4j_type(self) -> str:
        return "HAS_CONDITION" if self is RuleKind.CONDITION else "HAS_EXCEPTION"


# 개념 키의 최대 길이. AI-API-003이 conceptRefs로 받는 길이와 같아야 저장한 개념으로 콘텐츠를 만들 수 있다.
MAX_CONCEPT_KEY_LENGTH = 100


def concept_key(name: str) -> str:
    """개념 이름을 비교용 키로 바꾼다.

    LLM은 같은 개념을 "광합성", " 광합성 ", "광 합성"처럼 조금씩 다르게 쓸 수 있다.
    전각·반각 차이(NFKC), 대소문자, 연속 공백만 정규화하고 띄어쓰기 자체는 지우지 않는다.
    "광 합성"과 "광합성"까지 합치면 다른 개념이 잘못 합쳐질 위험이 더 크다고 판단했다.
    """
    normalized = unicodedata.normalize("NFKC", name)
    return re.sub(r"\s+", " ", normalized).strip().casefold()


@dataclass(frozen=True)
class ConceptNode:
    """검증을 통과한 핵심 개념 하나."""

    key: str  # concept_key()로 만든 비교용 키. 같은 자료 안에서 유일하다.
    name: str  # 화면에 보여 줄 원래 이름
    definition: str  # 개념 정의(한두 문장)
    chunk_ids: tuple[str, ...]  # 원문 근거 청크 ID. 최소 1개 이상이다.


@dataclass(frozen=True)
class ConceptRelation:
    """검증을 통과한 개념 사이 관계 하나. source/target은 ConceptNode.key다."""

    type: RelationType
    source: str
    target: str
    chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class ConceptRule:
    """개념에 붙는 적용 조건 또는 예외 하나. concept는 ConceptNode.key다."""

    concept: str
    kind: RuleKind
    text: str
    chunk_ids: tuple[str, ...]


@dataclass(frozen=True)
class ConceptGraph:
    """공통 자료 1건의 추출 결과 전체. 저장소에는 이 단위로 통째로 저장한다."""

    document_id: str
    # Spring이 보낸 처리 시도 번호(X-Source-Attempt-Id). 재시도 시 어느 시도의 결과인지 추적한다.
    source_attempt_id: str
    concepts: tuple[ConceptNode, ...] = ()
    relations: tuple[ConceptRelation, ...] = ()
    rules: tuple[ConceptRule, ...] = ()
    # 원 단원과 분할·통합 후보. 응답의 개수에는 넣지 않고 Neo4j에만 저장한다. (AI-API-002, DOC-API-013)
    source_units: "tuple[SourceUnit, ...]" = ()
    unit_candidates: "tuple[UnitCandidate, ...]" = ()

    @property
    def concept_count(self) -> int:
        return len(self.concepts)

    @property
    def relation_count(self) -> int:
        """응답의 relationCount. 개념과 개념 사이 관계(선행·상하위·혼동)만 센다.

        조건·예외는 개념에 붙는 설명이라 관계 수에 넣지 않았다. 명세 해석이 다르면 여기만 바꾸면 된다.
        """
        return len(self.relations)
