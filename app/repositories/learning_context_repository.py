"""AI-API-003 · 학습 콘텐츠 생성에 쓸 근거 원문과 개념 정보 조회 저장소

읽어 올 것
1. 근거 원문: 허용된 자료(documentIds)의 청크 본문 + 원문 위치(locatorId, 사람이 읽는 위치 p.3)
   → PostgreSQL tbl_source_chunk / tbl_source_locator (AI-API-001이 저장)
2. 개념 정보: 소주제 개념(conceptRefs)의 이름·정의, 혼동 개념, 적용 조건·예외
   → Neo4j (AI-API-002가 저장). 타이머 O/X 함정 문장의 재료가 된다(기획서 6-1).

아직 실제 DB 구현이 없으므로 인터페이스(Protocol)와 메모리 구현만 둔다.
명세의 "없을 때 대체(소주제 구성 고정 JSON)"는 메모리 구현에 고정 데이터를 넣어서 쓴다.
PostgreSQL·Neo4j 구현은 AI-API-001과 DOC-API-013(커리큘럼)이 develop에 merge된 뒤 추가한다.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class EvidenceChunk:
    """LLM에 근거로 보여 줄 원문 조각 1개."""

    document_id: str  # 공통 자료 번호(tbl_source.source_id)
    locator_id: str  # 원문 위치 ID. LLM 출력의 근거(locator_ids)와 이 값을 대조한다.
    locator: str  # 사람이 읽는 위치(예: "p.3"). 응답의 sources[].locator로 나간다.
    content: str  # 청크 본문(사용자 자료 원문). 로그에 남기지 않는다.


@dataclass(frozen=True)
class ConceptContext:
    """소주제 개념 1개의 정보. 값이 비어 있어도 생성은 진행한다(개념 ID만으로도 문항 연결은 가능)."""

    concept_id: str
    name: str = ""
    definition: str = ""
    confusions: tuple[str, ...] = field(default_factory=tuple)  # 헷갈리기 쉬운 개념 이름
    conditions: tuple[str, ...] = field(default_factory=tuple)  # 적용 조건
    exceptions: tuple[str, ...] = field(default_factory=tuple)  # 예외


class LearningContextRepository(Protocol):
    """서비스는 이 인터페이스에만 의존한다. 테스트에서는 메모리 구현으로 바꿔 끼운다."""

    async def find_evidence(
        self, document_ids: Sequence[str], concept_refs: Sequence[str]
    ) -> list[EvidenceChunk]:
        """허용된 자료 안에서 소주제 개념과 관련된 원문 조각을 원문 순서대로 돌려준다.

        - document_ids 밖의 자료는 절대 돌려주지 않는다.
        - 관련 원문이 없으면 [] → 서비스가 422 AI_INPUT_UNPROCESSABLE(근거 부족)로 응답한다.
        """
        ...

    async def find_concepts(
        self, document_ids: Sequence[str], concept_refs: Sequence[str]
    ) -> list[ConceptContext]:
        """요청한 개념의 정보를 돌려준다. 그래프에 없는 개념은 빠질 수 있다."""
        ...


class InMemoryLearningContextRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현(명세의 고정 JSON 대체용)."""

    def __init__(
        self,
        evidence: Sequence[EvidenceChunk] = (),
        concepts: Sequence[ConceptContext] = (),
        concept_locators: dict[str, Sequence[str]] | None = None,
    ):
        self._evidence = list(evidence)
        self._concepts = {concept.concept_id: concept for concept in concepts}
        # { conceptId: [locatorId, ...] } 개념이 설명된 원문 위치. 없으면 허용된 자료의 원문 전체를 쓴다.
        self._concept_locators = {key: set(value) for key, value in (concept_locators or {}).items()}

    async def find_evidence(
        self, document_ids: Sequence[str], concept_refs: Sequence[str]
    ) -> list[EvidenceChunk]:
        allowed = set(document_ids)
        # 1) 허용된 자료만 남긴다. 허용 목록이 비면 아무것도 돌려주지 않는다(전체 검색으로 넓히지 않음).
        chunks = [chunk for chunk in self._evidence if chunk.document_id in allowed]
        if not self._concept_locators:
            return chunks
        # 2) 개념별 원문 위치가 등록돼 있으면 소주제 개념과 관련된 조각만 남긴다.
        wanted = set().union(*(self._concept_locators.get(ref, set()) for ref in concept_refs))
        return [chunk for chunk in chunks if chunk.locator_id in wanted]

    async def find_concepts(
        self, document_ids: Sequence[str], concept_refs: Sequence[str]
    ) -> list[ConceptContext]:
        return [self._concepts[ref] for ref in concept_refs if ref in self._concepts]
