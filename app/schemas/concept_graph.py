"""AI-API-009 · 개념 분석 결과 조회 응답"""

from app.ontology.unit_candidates import CandidateReason
from app.schemas.base import CamelModel

class ConceptItem(CamelModel):
    """핵심 개념 1개"""

    # 자료 안에서 유일한 개념 키 (Neo4j Concept.key)
    key: str
    name: str


class PrerequisiteItem(CamelModel):
    """선행 관계 1개. before_key를 먼저 학습"""

    before_key: str
    after_key: str


class SourceUnitItem(CamelModel):
    """자료의 원 단원 1개"""

    # unit_candidates의 unit_keys가 가리키는 값
    key: str
    title: str
    # True면 title은 임시 제목
    title_missing: bool
    # 학습 순서
    concept_keys: list[str]


class UnitCandidateItem(CamelModel):
    """단원 분할·통합 제안 1개 (제안 1개 = 소주제 1개)"""

    # 제안 사유 (Spring Reason과 이름 동일)
    reason_code: CandidateReason
    unit_keys: list[str]
    # 학습 순서
    concept_keys: list[str]


class ConceptGraphResponse(CamelModel):
    """자료 1개의 개념 분석 결과 전체"""

    document_id: str
    # 이 결과를 만든 개념 추출 시도
    source_attempt_id: str
    concepts: list[ConceptItem]
    # 선행 관계만 포함
    prerequisites: list[PrerequisiteItem]
    # 원문 순서
    source_units: list[SourceUnitItem]
    # 제안이 없으면 빈 목록
    unit_candidates: list[UnitCandidateItem]