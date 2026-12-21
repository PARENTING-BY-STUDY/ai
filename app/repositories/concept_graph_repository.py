"""AI-API-002 · 개념 그래프 저장소

추출 결과(ConceptGraph)를 공통 자료 단위로 저장한다. 그래프 모양은 app/ontology/concept_graph.py 참고.

Neo4j 저장 규칙:
- 같은 documentId의 기존 결과를 지우고 새 결과를 쓰는 작업을 한 트랜잭션으로 묶는다.
  Spring이 실패 단계부터 재시도(DOC-009)하므로 같은 자료가 여러 번 들어와도 결과가 중복되면 안 된다.
- 관계 타입은 RelationType.neo4j_type / RuleKind.neo4j_type의 고정 값만 Cypher에 넣는다.
  (관계 타입은 파라미터로 바인딩할 수 없어서 문자열로 조립해야 하므로 외부 값을 넣지 않는다.)
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from neo4j import AsyncManagedTransaction, AsyncSession

from app.ontology.concept_graph import ConceptGraph, RelationType, RuleKind


class ConceptGraphRepository(Protocol):
    async def replace_document_graph(self, graph: ConceptGraph) -> None:
        """graph.document_id의 기존 추출 결과를 지우고 graph로 바꾼다(멱등 저장)."""
        ...


# 1단계 이어서. 이전 원 단원과 분할·통합 후보를 지운다. 후보의 TARGETS·COVERS 연결도 함께 지워진다. (AI-API-002)
# 반드시 1단계(_RESET_DOCUMENT)의 SET으로 자료 노드 쓰기 잠금을 잡은 뒤에 실행한다.
# 잠금 전에 지우면 같은 자료를 동시에 저장할 때 먼저 끝난 트랜잭션이 만든 단원을 보지 못하고
# 그 위에 다시 만들어 단원·후보·TARGETS가 중복된다(실제 Neo4j에서 단원 2개 → 4개 재현).
_RESET_UNITS = """
MATCH (d:Document {documentId: $document})-[:HAS_SOURCE_UNIT|HAS_UNIT_CANDIDATE]->(n)
WHERE n.documentId = $document
DETACH DELETE n
"""

# 1단계. 이번 자료의 이전 추출 결과를 정리한다. (AI-API-002)
# Cypher에서 (d:Document)는 자료 노드, (d)-[:HAS_CONCEPT]->(c)는 자료에서 개념으로 가는 연결이다.
# MERGE는 같은 documentId의 자료를 찾고 없으면 만든다. SET으로 이번 처리 시도 번호를 기록한다.
# MATCH는 자료에 연결된 개념 중 documentId까지 일치하는 것만 고른다.
# OPTIONAL MATCH를 써야 조건이나 예외가 없는 개념도 교체 대상에 남는다.
#
# 개념 하나에 규칙이 여러 개면 같은 개념이 여러 행에 나타난다. collect(DISTINCT ...)로 중복을 없앤다.
# DETACH DELETE는 이전 개념과 그 개념에 붙은 연결을 지운다. 자료와 청크 노드 자체는 남는다.
# 마지막에는 다른 연결이 하나도 남지 않은 규칙 노드만 지운다.
_RESET_DOCUMENT = """
MERGE (d:Document {documentId: $document})
SET d.sourceAttemptId = $attempt
WITH d
MATCH (d)-[:HAS_CONCEPT]->(c:Concept {documentId: $document})
OPTIONAL MATCH (c)-[:HAS_CONDITION|HAS_EXCEPTION]->(rule:Rule)
WITH collect(DISTINCT c) AS previous, collect(DISTINCT rule) AS rules
FOREACH (node IN previous | DETACH DELETE node)
WITH rules
UNWIND rules AS old
WITH old WHERE NOT (old)--()
DELETE old
"""

# 2단계. 새 개념을 만들고 그 근거가 된 청크를 연결한다.
# UNWIND는 목록의 각 요소를 한 행씩 꺼낸다. 첫 번째는 개념별로, 두 번째는 근거 청크별로 반복한다.
# 예를 들어 광합성의 근거가 ["1", "3"]이면 개념은 한 번 만들고 EVIDENCED_BY 연결은 두 개 만든다.
# 여러 개념이 같은 청크를 근거로 삼을 수 있으므로 Chunk는 MERGE로 재사용한다.
# AI-API-003은 이 연결을 따라 청크 번호를 얻고 실제 본문은 PostgreSQL에서 읽는다.
_WRITE_CONCEPTS = """
MATCH (d:Document {documentId: $document})
UNWIND $rows AS row
CREATE (d)-[:HAS_CONCEPT]->(c:Concept {documentId: $document, key: row.key,
                                      name: row.name, definition: row.definition})
WITH c, row
UNWIND row.chunks AS chunk
MERGE (ch:Chunk {chunkId: chunk})
MERGE (c)-[:EVIDENCED_BY]->(ch)
"""


# 5단계. 원 단원을 원문 순서대로 만든다. conceptKeys는 이 단원에 배정한 개념의 학습 순서다.
_WRITE_UNITS = """
MATCH (d:Document {documentId: $document})
UNWIND $rows AS row
CREATE (d)-[:HAS_SOURCE_UNIT]->(:SourceUnit {documentId: $document, unitKey: row.key, order: row.order,
    title: row.title, titleMissing: row.titleMissing, duplicateTitle: row.duplicateTitle,
    boundaryUncertain: row.boundaryUncertain, chunkIds: row.chunks, conceptKeys: row.concepts})
"""

# 6단계. 분할·통합 후보를 만든다. 후보 1개가 제안 소주제 1개다.
_WRITE_CANDIDATES = """
MATCH (d:Document {documentId: $document})
UNWIND $rows AS row
CREATE (d)-[:HAS_UNIT_CANDIDATE]->(:UnitCandidate {documentId: $document, candidateKey: row.key,
    kind: row.kind, order: row.order, part: row.part, partCount: row.partCount,
    reasonCode: row.reasonCode, reason: row.reason, chunkIds: row.chunks})
"""

# 후보와 대상 원 단원을 잇는다. 같은 트랜잭션에서 이전 노드를 지웠으므로 자료 번호와 키로 하나만 찾는다.
_WRITE_TARGETS = """
UNWIND $rows AS row
MATCH (u:UnitCandidate {documentId: $document, candidateKey: row.candidate})
MATCH (s:SourceUnit {documentId: $document, unitKey: row.unit})
CREATE (u)-[:TARGETS]->(s)
"""

# 후보가 덮는 개념을 학습 순서(order)와 함께 잇는다.
_WRITE_COVERS = """
UNWIND $rows AS row
MATCH (u:UnitCandidate {documentId: $document, candidateKey: row.candidate})
MATCH (c:Concept {documentId: $document, key: row.concept})
CREATE (u)-[:COVERS {order: row.order}]->(c)
"""


class Neo4jConceptGraphRepository:
    def __init__(self, session: Callable[[], AbstractAsyncContextManager[AsyncSession]]):
        self._session = session

    async def replace_document_graph(self, graph: ConceptGraph) -> None:
        # 중간에 실패해도 기존 결과를 잃지 않도록 교체 전체를 한 트랜잭션에서 수행한다. (AI-API-002)
        async with self._session() as session:
            # execute_write가 아래 _replace를 호출하면서 첫 번째 인수 tx를 넣어 준다.
            # 모든 쿼리가 성공하면 함께 확정하고, 예외가 전파되면 이 트랜잭션의 변경을 취소한다.
            await session.execute_write(self._replace, graph)

    @staticmethod
    async def _replace(tx: AsyncManagedTransaction, graph: ConceptGraph) -> None:
        # graph에는 서비스가 검증한 개념, 관계, 조건·예외가 들어 있다.
        # tx.run의 document=... 값은 쿼리 안의 $document에, rows=... 값은 $rows에 대응한다.
        document = graph.document_id
        # 자료 노드 잠금(1단계의 SET)을 먼저 잡아 같은 자료의 동시 저장을 순서대로 처리한다. (AI-API-002)
        await tx.run(_RESET_DOCUMENT, document=document, attempt=graph.source_attempt_id)
        await tx.run(_RESET_UNITS, document=document)
        await tx.run(_WRITE_CONCEPTS, document=document, rows=[
            {"key": c.key, "name": c.name, "definition": c.definition, "chunks": list(c.chunk_ids)}
            for c in graph.concepts
        ])
        # 3단계. 앞에서 만든 개념끼리 연결한다. 예를 들어 엽록체가 광합성의 선행 개념이면
        # (엽록체)-[:PREREQUISITE_OF]->(광합성)으로 저장하고, 해당 관계의 근거는 chunkIds에 둔다.
        # 종류별로 모아서 보내므로 같은 종류의 관계가 여러 개여도 쿼리는 한 번만 실행한다.
        # 관계 이름은 서버 Enum에서만 가져오고 모델이 만든 값은 매개변수로 전달한다.
        for relation in RelationType:
            links = [
                {"source": r.source, "target": r.target, "chunks": list(r.chunk_ids)}
                for r in graph.relations if r.type is relation
            ]
            if links:
                # 서로 다른 자료에 같은 이름의 개념이 있을 수 있어 양쪽 모두 자료 번호와 키를 함께 확인한다.
                # f-string에서 {{와 }}는 Cypher에 실제 중괄호 한 쌍을 전달하기 위한 표기다.
                await tx.run(f"""
                    UNWIND $rows AS row
                    MATCH (a:Concept {{documentId: $document, key: row.source}})
                    MATCH (b:Concept {{documentId: $document, key: row.target}})
                    CREATE (a)-[:{relation.neo4j_type} {{chunkIds: row.chunks}}]->(b)
                """, document=document, rows=links)
        # 4단계. 조건·예외는 다른 개념을 가리키는 대신 설명 문장을 가진 Rule 노드로 만든다.
        # 예를 들어 (광합성)-[:HAS_CONDITION]->(빛이 필요하다)처럼 연결한다.
        for kind in RuleKind:
            rules = [
                {"concept": r.concept, "text": r.text, "chunks": list(r.chunk_ids)}
                for r in graph.rules if r.kind is kind
            ]
            if rules:
                await tx.run(f"""
                    UNWIND $rows AS row
                    MATCH (c:Concept {{documentId: $document, key: row.concept}})
                    CREATE (c)-[:{kind.neo4j_type}]->(:Rule {{kind: $kind, text: row.text, chunkIds: row.chunks}})
                """, document=document, kind=kind.value, rows=rules)
        await Neo4jConceptGraphRepository._write_units(tx, graph)

    @staticmethod
    async def _write_units(tx: AsyncManagedTransaction, graph: ConceptGraph) -> None:
        # 원 단원과 후보는 개념을 만든 뒤에 써야 COVERS 연결이 새 개념을 찾는다. (AI-API-002)
        document = graph.document_id
        if graph.source_units:
            await tx.run(_WRITE_UNITS, document=document, rows=[
                {"key": u.key, "order": u.order, "title": u.title, "titleMissing": u.title_missing,
                 "duplicateTitle": u.duplicate_title, "boundaryUncertain": u.boundary_uncertain,
                 "chunks": list(u.chunk_ids), "concepts": list(u.concept_keys)}
                for u in graph.source_units
            ])
        if not graph.unit_candidates:
            return
        await tx.run(_WRITE_CANDIDATES, document=document, rows=[
            {"key": c.key, "kind": c.kind.value, "order": c.order, "part": c.part, "partCount": c.part_count,
             "reasonCode": c.reason_code.value, "reason": c.reason, "chunks": list(c.chunk_ids)}
            for c in graph.unit_candidates
        ])
        await tx.run(_WRITE_TARGETS, document=document, rows=[
            {"candidate": c.key, "unit": unit} for c in graph.unit_candidates for unit in c.unit_keys
        ])
        await tx.run(_WRITE_COVERS, document=document, rows=[
            {"candidate": c.key, "concept": concept, "order": order}
            for c in graph.unit_candidates for order, concept in enumerate(c.concept_keys, start=1)
        ])


class InMemoryConceptGraphRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현. 저장 결과를 바로 꺼내 확인할 수 있다."""

    def __init__(self):
        self._graphs: dict[str, ConceptGraph] = {}

    async def replace_document_graph(self, graph: ConceptGraph) -> None:
        # ConceptGraph는 불변(frozen) 객체라 그대로 보관해도 밖에서 바뀌지 않는다.
        self._graphs[graph.document_id] = graph

    def get(self, document_id: str) -> ConceptGraph | None:
        """테스트 확인용 조회."""
        return self._graphs.get(document_id)
