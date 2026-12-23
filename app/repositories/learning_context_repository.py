"""AI-API-003 · 학습 콘텐츠 생성에 쓸 근거 원문과 개념 정보 조회 저장소

읽어 올 것
1. 근거 원문: 허용된 자료(documentIds)의 청크 본문 + 원문 위치(locatorId, 사람이 읽는 위치 p.3)
   → PostgreSQL tbl_source_chunk / tbl_source_locator (AI-API-001이 저장)
2. 개념 정보: 소주제 개념(conceptRefs)의 이름·정의, 혼동 개념, 적용 조건·예외
   → Neo4j (AI-API-002가 저장). 타이머 O/X 함정 문장의 재료가 된다(기획서 6-1).
3. 여러 단계 떨어진 개념: 소주제 개념에서 관계를 2~3번 따라가야 닿는 개념과 그 경로
   → Neo4j. 심화 문제의 재료가 된다(기획서 6-2).

DB 구현은 AI-API-002의 개념 키와 청크 ID로 원문을 찾는다.
메모리 구현은 고정 데이터를 사용하는 테스트 전용이다.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from neo4j import AsyncSession
from psycopg import AsyncConnection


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
    document_id: str | None = None


@dataclass(frozen=True)
class ConceptPath:
    """소주제 개념에서 여러 단계 떨어진 개념까지의 경로 1개. 심화 문제의 재료다. (기획서 6-2)"""

    concept_id: str  # 출발점인 소주제 개념
    related_ids: tuple[str, ...]  # 경로에서 만나는 개념 ID(출발 개념 제외). 원문 근거를 찾을 때 쓴다.
    definitions: dict[str, str]  # { 개념 이름: 정의 }. 경로 순서대로이며 출발 개념을 포함한다.
    steps: tuple[tuple[str, str, str], ...]  # (출발 개념 이름, 관계, 도착 개념 이름)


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

    async def find_paths(self, document_ids: Sequence[str], concept_refs: Sequence[str]) -> list[ConceptPath]:
        """소주제 개념에서 여러 단계 떨어진 개념까지의 경로를 돌려준다. 허용된 같은 자료 안에서만 찾는다."""
        ...


_CONCEPTS = """
MATCH (d:Document)-[:HAS_CONCEPT]->(c:Concept)-[:EVIDENCED_BY]->(ch:Chunk)
WHERE d.documentId = c.documentId AND toString(c.documentId) IN $documents AND c.key IN $refs
WITH c, collect(DISTINCT toString(ch.chunkId)) AS chunks
OPTIONAL MATCH (c)-[:CONFUSED_WITH]-(other:Concept)
WHERE other.documentId = c.documentId
WITH c, chunks, collect(DISTINCT other.name) AS confusions
OPTIONAL MATCH (c)-[r:HAS_CONDITION|HAS_EXCEPTION]->(rule:Rule)
RETURN toString(c.documentId) AS document, c.key AS key, c.name AS name,
       c.definition AS definition, chunks, confusions,
       collect(DISTINCT CASE WHEN type(r) = 'HAS_CONDITION' THEN rule.text END) AS conditions,
       collect(DISTINCT CASE WHEN type(r) = 'HAS_EXCEPTION' THEN rule.text END) AS exceptions
ORDER BY document, key
"""

# 관계를 2~3번 따라가야 닿는 개념을 찾는다. 바로 이어진 개념은 기본 문제에서 이미 쓰므로 뺀다. (기획서 6-2)
# 경로의 모든 개념이 같은 자료여야 한다. 도착 개념마다 가장 짧은 경로 1개, 출발 개념마다 최대 3개만 쓴다.
_PATHS = """
MATCH path = (c:Concept)-[:PREREQUISITE_OF|BROADER_THAN|CONFUSED_WITH*2..3]-(far:Concept)
WHERE toString(c.documentId) IN $documents AND c.key IN $refs AND far <> c
  AND all(n IN nodes(path) WHERE n.documentId = c.documentId)
  AND NOT (c)-[:PREREQUISITE_OF|BROADER_THAN|CONFUSED_WITH]-(far)
WITH c, far, path ORDER BY length(path), [n IN nodes(path) | n.key]
WITH c, far, collect(path)[0] AS path
ORDER BY c.documentId, c.key, length(path), far.key
WITH c, collect(path)[..3] AS paths
UNWIND paths AS path
RETURN c.key AS key,
       [n IN nodes(path) | {key: n.key, name: n.name, definition: n.definition}] AS concepts,
       [r IN relationships(path) | [startNode(r).name, type(r), endNode(r).name]] AS steps
"""

# 자료와 청크를 쌍으로 대조한다. 같은 위치의 여러 청크는 하나로 합쳐 locator_id 중복을 막는다.
_EVIDENCE = """
SELECT l.source_id, l.locator_id, l.page_no, l.line_start, l.line_end, l.heading, l.paragraph_no,
       string_agg(c.chunk_text, E'\\n' ORDER BY c.chunk_id)
FROM unnest(%s::bigint[], %s::bigint[]) AS allowed(source_id, chunk_id)
JOIN public.tbl_source_chunk c ON c.chunk_id = allowed.chunk_id
JOIN public.tbl_source_locator l ON l.locator_id = c.locator_id AND l.source_id = allowed.source_id
GROUP BY l.locator_id
ORDER BY l.source_id, l.page_no, l.line_start, l.paragraph_no, l.locator_id
"""


def _location(page, start, end, heading, paragraph) -> str:
    if page is not None:
        return f"p.{page}"
    if start is not None:
        position = f"{start}~{end}줄" if end is not None and end != start else f"{start}줄"
    else:
        position = f"{paragraph}문단" if paragraph is not None else ""
    return " · ".join(part for part in ((heading or "").strip(), position) if part)


class DbLearningContextRepository:
    """요청 안에서 동일한 자료·개념 조합의 그래프 결과를 한 번만 읽는다. (AI-API-003)"""

    def __init__(
        self,
        connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]],
        session: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    ):
        self._connection = connection
        self._session = session
        self._cache = {}

    async def _graph(self, document_ids, concept_refs):
        if not document_ids or not concept_refs:
            return []
        key = (tuple(document_ids), tuple(concept_refs))
        if key not in self._cache:
            async with self._session() as session:
                result = await session.run(_CONCEPTS, documents=list(document_ids), refs=list(concept_refs))
                self._cache[key] = [
                    row async for row in result
                    if row["document"] in document_ids and row["key"] in concept_refs
                ]
        return self._cache[key]

    async def find_evidence(self, document_ids: Sequence[str], concept_refs: Sequence[str]) -> list[EvidenceChunk]:
        rows = await self._graph(document_ids, concept_refs)
        pairs = {(int(row["document"]), int(chunk)) for row in rows for chunk in row["chunks"]}
        if not pairs:
            return []
        documents, chunks = zip(*sorted(pairs))
        async with self._connection() as conn:
            cursor = await conn.execute(_EVIDENCE, (list(documents), list(chunks)))
            evidence = []
            async for doc, locator, page, start, end, heading, paragraph, content in cursor:
                position = _location(page, start, end, heading, paragraph)
                if str(doc) in document_ids:
                    # 쪽·제목이 비어도 실제 원문 위치 번호는 유지한다. (AI-API-003)
                    position = position or f"원문 위치 {locator}"
                    evidence.append(EvidenceChunk(str(doc), str(locator), position, content))
            return evidence

    async def find_concepts(self, document_ids: Sequence[str], concept_refs: Sequence[str]) -> list[ConceptContext]:
        rows = await self._graph(document_ids, concept_refs)
        return [
            ConceptContext(row["key"], row["name"] or "", row["definition"] or "",
                           tuple(row["confusions"]), tuple(row["conditions"]), tuple(row["exceptions"]),
                           document_id=row["document"])
            for row in rows
        ]

    async def find_paths(self, document_ids: Sequence[str], concept_refs: Sequence[str]) -> list[ConceptPath]:
        if not document_ids or not concept_refs:
            return []
        async with self._session() as session:
            result = await session.run(_PATHS, documents=list(document_ids), refs=list(concept_refs))
            return [
                ConceptPath(
                    row["key"],
                    tuple(node["key"] for node in row["concepts"] if node["key"] != row["key"]),
                    {node["name"] or "": node["definition"] or "" for node in row["concepts"]},
                    tuple(tuple(step) for step in row["steps"]),
                )
                async for row in result
            ]


class InMemoryLearningContextRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현(명세의 고정 JSON 대체용)."""

    def __init__(
        self,
        evidence: Sequence[EvidenceChunk] = (),
        concepts: Sequence[ConceptContext] = (),
        concept_locators: dict[str, Sequence[str]] | None = None,
        paths: Sequence[ConceptPath] = (),
    ):
        self._paths = list(paths)
        self._evidence = list(evidence)
        self._concepts = list(concepts)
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
        if not document_ids:
            return []
        return [
            concept for ref in concept_refs for concept in self._concepts
            if concept.concept_id == ref and (concept.document_id is None or concept.document_id in document_ids)
        ]

    async def find_paths(self, document_ids: Sequence[str], concept_refs: Sequence[str]) -> list[ConceptPath]:
        return [path for path in self._paths if document_ids and path.concept_id in concept_refs]
