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

# 아래 세 관계는 도착 개념 b도 같은 자료의 개념인지 확인한다. (WHERE b.documentId = $document)
# 출발 개념 a는 자료에서 HAS_CONCEPT로 찾으므로 이미 이 자료의 개념이다. b는 관계만 따라가서 찾기 때문에,
# 다른 자료로 잘못 이어진 관계가 저장되어 있으면 키가 같은 다른 자료의 개념을 이 자료의 것으로 착각할 수 있다.
# 잘못된 관계만 빠지고 같은 자료의 정상 관계는 그대로 나온다.

# 선행 관계 (a → b)
_PREREQUISITES = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(a:Concept)-[:PREREQUISITE_OF]->(b:Concept)
WHERE b.documentId = $document
RETURN a.key AS before_key, b.key AS after_key
ORDER BY before_key, after_key
"""

# 상하위 관계 (a → b, a가 더 넓은 개념). 화살표 방향은 저장할 때와 같다. (DOC-011)
# 읽는 순서: 자료(Document) → 그 자료의 개념 a → a가 포함하는 같은 자료의 개념 b
# ORDER BY는 조회할 때마다 결과 순서가 바뀌지 않게 한다.
_HIERARCHIES = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(a:Concept)-[:BROADER_THAN]->(b:Concept)
WHERE b.documentId = $document
RETURN a.key AS broader_key, b.key AS narrower_key
ORDER BY broader_key, narrower_key
"""

# 혼동 관계 (방향 없음). 저장할 때 키 순서로 한 방향만 만들기 때문에 (app/ontology/concept_graph.py)
# 저장된 화살표대로만 읽으면 된다. 양방향으로 읽으면 같은 관계가 두 번 나온다. (DOC-011)
_CONFUSIONS = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(a:Concept)-[:CONFUSED_WITH]->(b:Concept)
WHERE b.documentId = $document
RETURN a.key AS first_key, b.key AS second_key
ORDER BY first_key, second_key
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
            # 선행 관계와 같은 트랜잭션 안에서 이어서 읽는다. 조회 도중 자료가 다시 분석되면
            # 아래의 시도 번호 비교에서 걸러지므로, 옛 결과와 새 결과가 섞여 나가지 않는다. (DOC-011)
            "hierarchies": await rows(_HIERARCHIES),
            "confusions": await rows(_CONFUSIONS),
            "source_units": await rows(_SOURCE_UNITS),
            "unit_candidates": await rows(_UNIT_CANDIDATES),
        }
            # 조회 중 결과가 교체되면 재시도 대상으로 처리
        if await rows(_ATTEMPT) != attempt:
            raise ConceptGraphChangedError
        return ConceptGraphResponse(document_id=document_id, **attempt[0], **graph)