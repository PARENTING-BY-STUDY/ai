"""개념 그래프 삭제 저장소 (DOC-API-002)"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from neo4j import AsyncManagedTransaction, AsyncSession


class ConceptGraphDeleteRepository(Protocol):
    async def delete_document_graph(self, document_id: str) -> None:
        """자료의 그래프 전체 삭제. 이미 없는 자료도 오류 없이 종료"""
        ...


# 1. 자료 잠금 (같은 자료의 개념 추출 저장과 동시 실행 방지)
_LOCK_DOCUMENT = """
MATCH (d:Document {documentId: $document})
SET d.deleting = true
"""

# 2. 원 단원, 분할·통합 후보 삭제
_DELETE_UNITS = """
MATCH (:Document {documentId: $document})-[:HAS_SOURCE_UNIT|HAS_UNIT_CANDIDATE]->(n)
WHERE n.documentId = $document
DETACH DELETE n
"""

# 3. 개념 삭제 후 연결이 없어진 조건·예외, 근거 청크 삭제
_DELETE_CONCEPTS = """
MATCH (:Document {documentId: $document})-[:HAS_CONCEPT]->(c:Concept {documentId: $document})
OPTIONAL MATCH (c)-[:HAS_CONDITION|HAS_EXCEPTION|EVIDENCED_BY]->(n)
WITH collect(DISTINCT c) AS concepts, collect(DISTINCT n) AS linked
FOREACH (concept IN concepts | DETACH DELETE concept)
WITH linked
UNWIND linked AS node
WITH node WHERE NOT (node)--()
DELETE node
"""


# 4. 자료 삭제
_DELETE_DOCUMENT = """
MATCH (d:Document {documentId: $document})
DETACH DELETE d
"""


class Neo4jConceptGraphDeleteRepository:
    def __init__(self, session: Callable[[], AbstractAsyncContextManager[AsyncSession]]):
        self._session = session

    async def delete_document_graph(self, document_id: str) -> None:
        # 중간 실패 시 일부만 삭제되지 않도록 한 트랜잭션에서 실행
        async with self._session() as session:
            await session.execute_write(self._delete, document_id)

    @staticmethod
    async def _delete(tx: AsyncManagedTransaction, document_id: str) -> None:
        """1~4번 쿼리를 순서대로 실행"""
        for query in (_LOCK_DOCUMENT, _DELETE_UNITS, _DELETE_CONCEPTS, _DELETE_DOCUMENT):
            result = await tx.run(query, document=document_id)
            await result.consume()