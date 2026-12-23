"""AI-API-005 · 허용 자료에 한정한 청크 및 개념 관계 검색."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from neo4j import AsyncSession
from pgvector import Vector
from psycopg import AsyncConnection


@dataclass(frozen=True)
class ChatChunk:
    document_id: str
    chunk_id: str
    locator_id: str
    locator: str
    content: str


@dataclass(frozen=True)
class GraphFact:
    document_id: str
    kind: str
    source: str
    target: str
    chunk_ids: tuple[str, ...]


class ChatContextRepository(Protocol):
    async def find_similar(
        self, document_ids: Sequence[str], embedding: list[float], limit: int,
    ) -> list[ChatChunk]: ...

    async def find_graph_facts(
        self, document_ids: Sequence[str], seeds: Sequence[ChatChunk],
    ) -> list[GraphFact]: ...

    async def find_chunks(
        self, document_ids: Sequence[str], pairs: Sequence[tuple[str, str]],
    ) -> list[ChatChunk]: ...


# 사용자 입력은 모두 바인딩하고 허용 자료를 먼저 제한한다. 빈 범위는 호출하지 않는다.
_SIMILAR = """
SELECT l.source_id, c.chunk_id, l.locator_id, l.page_no, l.line_start, l.line_end,
       l.heading, l.paragraph_no, c.chunk_text
FROM public.tbl_source_chunk c
JOIN public.tbl_source_locator l ON l.locator_id = c.locator_id
WHERE l.source_id = ANY(%s::bigint[]) AND c.embedding IS NOT NULL
  AND c.chunk_text ~ '[^[:space:]]'
ORDER BY c.embedding <=> %s::vector, c.chunk_id
LIMIT %s
"""

_GRAPH = """
UNWIND range(0, size($seeds) - 1) AS seedRank
WITH $seeds[seedRank] AS seed, seedRank
MATCH (d:Document)-[:HAS_CONCEPT]->(c:Concept)-[:EVIDENCED_BY]->(ch:Chunk)
WHERE d.documentId IN $documents AND d.documentId = seed.documentId
  AND c.documentId = d.documentId AND toString(ch.chunkId) = seed.chunkId
WITH d, c, min(seedRank) AS seedRank
WITH d, c, seedRank,
     EXISTS { MATCH (c)-[:HAS_CONDITION|HAS_EXCEPTION]->(:Rule) } AS hasRule
ORDER BY seedRank, hasRule DESC, d.documentId, c.key
LIMIT 12
CALL (d, c) {
    MATCH (c)-[:EVIDENCED_BY]->(e:Chunk)
    RETURN 'CONCEPT' AS kind, c.name AS source, c.definition AS target,
           collect(DISTINCT toString(e.chunkId)) AS chunks
    UNION ALL
    MATCH (c)-[r:PREREQUISITE_OF|BROADER_THAN|CONFUSED_WITH]-(other:Concept)
    WHERE other.documentId = d.documentId AND (d)-[:HAS_CONCEPT]->(other)
    RETURN type(r) AS kind, startNode(r).name AS source, endNode(r).name AS target,
           coalesce(r.chunkIds, []) AS chunks
    UNION ALL
    MATCH (c)-[r:HAS_CONDITION|HAS_EXCEPTION]->(rule:Rule)
    RETURN type(r) AS kind, c.name AS source, rule.text AS target,
           coalesce(rule.chunkIds, []) AS chunks
}
WITH d.documentId AS document, kind, source, target, chunks, min(seedRank) AS seedRank
RETURN document, kind, source, target, chunks
ORDER BY seedRank,
         CASE kind WHEN 'HAS_EXCEPTION' THEN 0 WHEN 'HAS_CONDITION' THEN 1 ELSE 2 END,
         document, kind, source, target
LIMIT 24
"""

# 그래프의 청크 ID 역시 공통 자료 ID와 함께 PostgreSQL에서 재검증한다.
_CHUNKS = """
SELECT l.source_id, c.chunk_id, l.locator_id, l.page_no, l.line_start, l.line_end,
       l.heading, l.paragraph_no, c.chunk_text
FROM unnest(%s::bigint[], %s::bigint[]) AS requested(source_id, chunk_id)
JOIN public.tbl_source_chunk c ON c.chunk_id = requested.chunk_id
JOIN public.tbl_source_locator l ON l.locator_id = c.locator_id AND l.source_id = requested.source_id
WHERE l.source_id = ANY(%s::bigint[]) AND c.chunk_text ~ '[^[:space:]]'
ORDER BY l.source_id, c.chunk_id
"""


def format_locator(page, start, end, heading, paragraph) -> str:
    """PDF 쪽, TXT/Markdown 줄, Word/HWP 제목·문단 위치를 보존한다."""
    if page is not None:
        return f"p.{page}"
    position = ""
    if start is not None:
        position = f"{start}~{end}줄" if end is not None and end != start else f"{start}줄"
    elif paragraph is not None:
        position = f"{paragraph}문단"
    return " · ".join(part for part in ((heading or "").strip(), position) if part)


def _to_chunk(row) -> ChatChunk:
    document, chunk, locator_id, page, start, end, heading, paragraph, content = row
    locator = format_locator(page, start, end, heading, paragraph) or f"원문 위치 {locator_id}"
    return ChatChunk(str(document), str(chunk), str(locator_id), locator, content)


def _valid_id(value: str) -> bool:
    return (value.isascii() and value.isdecimal() and len(value) <= 19
            and 0 < int(value) <= 2**63 - 1 and str(int(value)) == value)


class DbChatContextRepository:
    def __init__(
        self,
        connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]],
        session: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    ):
        self._connection = connection
        self._session = session

    async def find_similar(
        self, document_ids: Sequence[str], embedding: list[float], limit: int,
    ) -> list[ChatChunk]:
        if not document_ids:
            return []
        async with self._connection() as connection:
            cursor = await connection.execute(_SIMILAR, (
                [int(doc) for doc in document_ids], Vector(embedding), limit,
            ))
            return [_to_chunk(row) for row in await cursor.fetchall()]

    async def find_graph_facts(
        self, document_ids: Sequence[str], seeds: Sequence[ChatChunk],
    ) -> list[GraphFact]:
        allowed = set(document_ids)
        scoped = [
            {"documentId": chunk.document_id, "chunkId": chunk.chunk_id}
            for chunk in seeds if chunk.document_id in allowed
        ]
        if not scoped:
            return []
        async with self._session() as session:
            result = await session.run(_GRAPH, documents=list(document_ids), seeds=scoped)
            facts = []
            async for row in result:
                if row["document"] not in allowed:
                    continue
                chunks = tuple(str(chunk) for chunk in row["chunks"] if _valid_id(str(chunk)))
                if chunks:
                    facts.append(GraphFact(row["document"], row["kind"], row["source"] or "",
                                           row["target"] or "", chunks))
            return facts

    async def find_chunks(
        self, document_ids: Sequence[str], pairs: Sequence[tuple[str, str]],
    ) -> list[ChatChunk]:
        allowed = set(document_ids)
        scoped = sorted({(doc, chunk) for doc, chunk in pairs if doc in allowed and _valid_id(chunk)})
        if not scoped:
            return []
        documents, chunks = zip(*scoped)
        async with self._connection() as connection:
            cursor = await connection.execute(_CHUNKS, (
                [int(doc) for doc in documents], [int(chunk) for chunk in chunks],
                [int(doc) for doc in document_ids],
            ))
            return [_to_chunk(row) for row in await cursor.fetchall()]
