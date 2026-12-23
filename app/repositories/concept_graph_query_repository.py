"""AI-API-009 · 개념 분석 결과 조회 저장소"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from neo4j import AsyncManagedTransaction, AsyncSession

from app.schemas.concept_graph import ConceptGraphResponse


class ConceptGraphChangedError(Exception):
    """조회 중 분석 결과 교체 (재시도 대상)"""


class ConceptGraphQueryRepository(Protocol):
    async def find_graph(self, document_id: str) -> ConceptGraphResponse | None:
        """저장된 분석 결과. 자료가 없으면 None"""
        ...


# 별칭은 ConceptGraphResponse 필드명과 동일하게 유지

# 개념 추출 시도
_ATTEMPT = """
MATCH (d:Document {documentId: $document})
RETURN d.sourceAttemptId AS source_attempt_id
"""

# 핵심 개념
_CONCEPTS = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(c:Concept)
RETURN c.key AS key, c.name AS name
ORDER BY key
"""

# 선행 관계 (a → b)
_PREREQUISITES = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(a:Concept)-[:PREREQUISITE_OF]->(b:Concept)
RETURN a.key AS before_key, b.key AS after_key
ORDER BY before_key, after_key
"""

# 원 단원 (원문 순서)
_SOURCE_UNITS = """
MATCH (:Document {documentId: $document})-[:HAS_SOURCE_UNIT]->(s:SourceUnit)
RETURN s.unitKey AS key, s.title AS title, s.titleMissing AS title_missing, s.conceptKeys AS concept_keys
ORDER BY s.order
"""

# 단원 분할·통합 제안 (연결 누락 포함, 정합성은 서비스에서 검증)
_UNIT_CANDIDATES = """
MATCH (:Document {documentId: $document})-[:HAS_UNIT_CANDIDATE]->(u:UnitCandidate)
OPTIONAL MATCH (u)-[:TARGETS]->(s:SourceUnit)
WITH u, s ORDER BY s.order
WITH u, collect(s.unitKey) AS unit_keys
OPTIONAL MATCH (u)-[r:COVERS]->(c:Concept)
WITH u, unit_keys, r, c ORDER BY r.order
WITH u, unit_keys, collect(c.key) AS concept_keys
RETURN u.reasonCode AS reason_code, unit_keys, concept_keys
ORDER BY u.order
"""


class Neo4jConceptGraphQueryRepository:
    def __init__(self, session: Callable[[], AbstractAsyncContextManager[AsyncSession]]):
        self._session = session

    async def find_graph(self, document_id: str) -> ConceptGraphResponse | None:
        async with self._session() as session:
            return await session.execute_read(self._read, document_id)

    @staticmethod
    async def _read(tx: AsyncManagedTransaction, document_id: str) -> ConceptGraphResponse | None:
        async def rows(query: str) -> list[dict[str, Any]]:
            result = await tx.run(query, document=document_id)
            return await result.data()

        attempt = await rows(_ATTEMPT)
        if not attempt:
            return None
        graph = {
            "concepts": await rows(_CONCEPTS),
            "prerequisites": await rows(_PREREQUISITES),
            "source_units": await rows(_SOURCE_UNITS),
            "unit_candidates": await rows(_UNIT_CANDIDATES),
        }
            # 조회 중 결과가 교체되면 재시도 대상으로 처리
        if await rows(_ATTEMPT) != attempt:
            raise ConceptGraphChangedError
        return ConceptGraphResponse(document_id=document_id, **attempt[0], **graph)