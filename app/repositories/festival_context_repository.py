"""AI-API-004 · 수확제 콘텐츠 생성용 근거 원문·개념·보충 용어 저장소

읽어 올 것
1. 소주제 → 공통 자료(source_id) 및 Neo4j 개념 키(concept_key)
   → PostgreSQL tbl_subtopic, tbl_subtopic_concept
2. 개념 상세(이름·정의·혼동 개념·조건·예외) 및 근거 청크 ID
   → Neo4j (AI-API-002가 저장)
3. 근거 원문과 위치(documentId, locatorId, locator)
   → PostgreSQL tbl_source_chunk, tbl_source_locator (AI-API-001이 저장)
4. 스피드 빙고 9칸 미만 보충용 용어(정리 노트·플래시카드·아르바이트 풀이 문제)
   → PostgreSQL tbl_note_block / tbl_note_block_evidence / tbl_question / tbl_question_evidence
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

from neo4j import AsyncSession
from psycopg import AsyncConnection


@dataclass(frozen=True)
class FestivalEvidenceChunk:
    """수확제 출제 근거 원문 조각 1개."""

    document_id: str
    locator_id: str
    locator: str
    content: str


@dataclass(frozen=True)
class FestivalConceptContext:
    """소주제에 연결된 핵심 개념 1개의 정보."""

    concept_id: str
    name: str = ""
    definition: str = ""
    confusions: tuple[str, ...] = field(default_factory=tuple)
    conditions: tuple[str, ...] = field(default_factory=tuple)
    exceptions: tuple[str, ...] = field(default_factory=tuple)
    document_id: str | None = None


@dataclass(frozen=True)
class BingoFallbackTerm:
    """스피드 빙고 용어 9개 미만 시 정리 노트·학습 문항에서 보충하는 용어 1개."""

    term: str
    definition: str
    document_id: str
    locator_id: str
    locator: str


@dataclass(frozen=True)
class FestivalContext:
    """수확제 생성 한 번에 필요한 근거·개념·보충 용어 묶음."""

    evidence: list[FestivalEvidenceChunk] = field(default_factory=list)
    concepts: list[FestivalConceptContext] = field(default_factory=list)
    bingo_fallback_terms: list[BingoFallbackTerm] = field(default_factory=list)


class FestivalContextRepository(Protocol):
    """서비스가 의존하는 저장소 인터페이스."""

    async def load_context(
        self,
        game_id: str,
        subtopic_ids: Sequence[str],
        *,
        include_bingo_fallback: bool = False,
    ) -> FestivalContext:
        """허용된 subtopic_ids 범위의 원문 근거·개념(필요 시 빙고 보충 용어)을 조회한다."""
        ...


_SUBTOPIC_CONCEPTS = """
SELECT s.subtopic_id, s.source_id, sc.concept_key
FROM public.tbl_subtopic s
LEFT JOIN public.tbl_subtopic_concept sc ON sc.subtopic_id = s.subtopic_id
WHERE s.subtopic_id = ANY(%s::bigint[])
ORDER BY s.source_id, s.sort_no, s.subtopic_id, sc.concept_key
"""

_NEO4J_CONCEPTS = """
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

_EVIDENCE_BY_CHUNKS = """
SELECT l.source_id, l.locator_id, l.page_no, l.line_start, l.line_end, l.heading, l.paragraph_no,
       string_agg(c.chunk_text, E'\\n' ORDER BY c.chunk_id)
FROM unnest(%s::bigint[], %s::bigint[]) AS allowed(source_id, chunk_id)
JOIN public.tbl_source_chunk c ON c.chunk_id = allowed.chunk_id
JOIN public.tbl_source_locator l ON l.locator_id = c.locator_id AND l.source_id = allowed.source_id
GROUP BY l.locator_id
ORDER BY l.source_id, l.page_no, l.line_start, l.paragraph_no, l.locator_id
"""

# Neo4j 청크 연결이 비어 있는 소주제라도 노트·문항 근거가 있으면 허용된 소주제 범위 안에서 원문을 조회한다.
_EVIDENCE_BY_SUBTOPICS = """
WITH scoped_locators AS (
    SELECT DISTINCT s.source_id, nbe.locator_id
    FROM public.tbl_subtopic s
    JOIN public.tbl_note_block nb ON nb.subtopic_id = s.subtopic_id
    JOIN public.tbl_note_block_evidence nbe ON nbe.block_id = nb.block_id
    WHERE s.subtopic_id = ANY(%s::bigint[])
    UNION
    SELECT DISTINCT s.source_id, qe.locator_id
    FROM public.tbl_subtopic s
    JOIN public.tbl_question q ON q.subtopic_id = s.subtopic_id
    JOIN public.tbl_question_evidence qe ON qe.question_id = q.question_id
    WHERE s.subtopic_id = ANY(%s::bigint[])
)
SELECT l.source_id, l.locator_id, l.page_no, l.line_start, l.line_end, l.heading, l.paragraph_no,
       string_agg(c.chunk_text, E'\\n' ORDER BY c.chunk_id)
FROM scoped_locators sl
JOIN public.tbl_source_locator l ON l.locator_id = sl.locator_id AND l.source_id = sl.source_id
JOIN public.tbl_source_chunk c ON c.locator_id = l.locator_id
GROUP BY l.locator_id
ORDER BY l.source_id, l.page_no, l.line_start, l.paragraph_no, l.locator_id
"""

# 스피드 빙고 용어 보충 1: 요청 소주제 및 해금된 정리 노트·플래시카드(QA)에서 용어·설명을 우선순위로 조회한다. (AI-API-004)
_BINGO_NOTE_FALLBACK = """
SELECT DISTINCT ON (nb.block_id)
       l.source_id, l.locator_id, l.page_no, l.line_start, l.line_end, l.heading, l.paragraph_no,
       nb.block_type, nb.render_payload, nbe.evidence_excerpt,
       CASE WHEN nb.subtopic_id = ANY(%s::bigint[]) THEN 0 ELSE 1 END AS priority
FROM public.tbl_note_block nb
JOIN public.tbl_subtopic s ON s.subtopic_id = nb.subtopic_id
JOIN public.tbl_note_block_evidence nbe ON nbe.block_id = nb.block_id
JOIN public.tbl_source_locator l ON l.locator_id = nbe.locator_id AND l.source_id = s.source_id
WHERE nb.subtopic_id = ANY(%s::bigint[])
   OR (
       %s::bigint IS NOT NULL AND EXISTS (
           SELECT 1
           FROM public.tbl_daughter d
           JOIN public.tbl_member_material mm ON mm.member_id = d.member_id AND mm.removed_at IS NULL
           JOIN public.tbl_subject_progress sp ON sp.material_id = mm.material_id
           JOIN public.tbl_chapter_unlock cu ON cu.progress_id = sp.progress_id
           WHERE d.daughter_id = %s::bigint
             AND mm.source_id = s.source_id
             AND cu.subtopic_id = nb.subtopic_id
       )
   )
ORDER BY nb.block_id, l.locator_id
"""

# 스피드 빙고 용어 보충 2: 해당 딸이 아르바이트(채점형 퀴즈)에서 푼 문항 중 원문 근거가 있는 항목을 조회한다. (AI-API-004)
_BINGO_SOLVED_QUESTION_FALLBACK = """
SELECT DISTINCT ON (q.question_id)
       l.source_id, l.locator_id, l.page_no, l.line_start, l.line_end, l.heading, l.paragraph_no,
       q.prompt, q.model_answer
FROM public.tbl_month_plan mp
JOIN public.tbl_action_slot slot ON slot.month_plan_id = mp.month_plan_id
JOIN public.tbl_slot_question sq ON sq.slot_id = slot.slot_id
JOIN public.tbl_question q ON q.question_id = sq.original_question_id
JOIN public.tbl_subtopic s ON s.subtopic_id = q.subtopic_id
JOIN public.tbl_question_evidence qe ON qe.question_id = q.question_id
JOIN public.tbl_source_locator l ON l.locator_id = qe.locator_id AND l.source_id = s.source_id
WHERE mp.daughter_id = %s::bigint
  AND sq.answer_state IS NOT NULL
  AND q.model_answer IS NOT NULL
ORDER BY q.question_id, l.locator_id
LIMIT 20
"""

_PG_BIGINT_MAX = 9_223_372_036_854_775_807


def _parse_int_id(value: str) -> int | None:
    stripped = value.strip()
    if stripped.isascii() and stripped.isdecimal():
        parsed = int(stripped)
        if 1 <= parsed <= _PG_BIGINT_MAX:
            return parsed
    return None


def _location(page, start, end, heading, paragraph) -> str:
    if page is not None:
        return f"p.{page}"
    if start is not None:
        position = f"{start}~{end}줄" if end is not None and end != start else f"{start}줄"
    else:
        position = f"{paragraph}문단" if paragraph is not None else ""
    return " · ".join(part for part in ((heading or "").strip(), position) if part)


def _extract_term_definition(payload: Any, excerpt: str) -> tuple[str, str] | None:
    """정리 노트 칸의 표시 데이터(JSONB)에서 빙고 용어와 설명 한 쌍을 추출한다."""
    text = ""
    if isinstance(payload, dict):
        term = str(payload.get("term") or payload.get("question") or payload.get("title") or "").strip()
        definition = str(payload.get("definition") or payload.get("answer") or payload.get("content") or "").strip()
        if term and definition and term != definition:
            return term[:80], definition[:300]
        text = str(payload.get("content") or payload.get("text") or "").strip()
    elif isinstance(payload, str):
        text = payload.strip()

    for separator in ("→", "->", ":", " - "):
        if separator in text:
            left, right = (part.strip() for part in text.split(separator, 1))
            if left and right:
                return left[:80], right[:300]

    fallback_excerpt = (excerpt or "").strip()
    if text and fallback_excerpt and text != fallback_excerpt:
        return text[:80], fallback_excerpt[:300]
    return None


class DbFestivalContextRepository:
    """PostgreSQL과 Neo4j에서 허용된 소주제 범위의 출제 근거를 조회한다. (AI-API-004)"""

    def __init__(
        self,
        connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]],
        session: Callable[[], AbstractAsyncContextManager[AsyncSession]],
    ):
        self._connection = connection
        self._session = session

    async def load_context(
        self,
        game_id: str,
        subtopic_ids: Sequence[str],
        *,
        include_bingo_fallback: bool = False,
    ) -> FestivalContext:
        numeric_subtopics = [parsed for raw in subtopic_ids if (parsed := _parse_int_id(raw)) is not None]
        if not numeric_subtopics:
            return FestivalContext()

        allowed_pairs: set[tuple[str, str]] = set()
        allowed_docs: set[str] = set()
        concept_keys: set[str] = set()

        async with self._connection() as conn:
            cursor = await conn.execute(_SUBTOPIC_CONCEPTS, (numeric_subtopics,))
            async for _subtopic_id, source_id, concept_key in cursor:
                doc_id = str(source_id)
                allowed_docs.add(doc_id)
                if concept_key:
                    allowed_pairs.add((doc_id, concept_key))
                    concept_keys.add(concept_key)

        if not allowed_docs:
            return FestivalContext()

        concepts: list[FestivalConceptContext] = []
        chunk_pairs: set[tuple[int, int]] = set()

        if allowed_pairs:
            async with self._session() as session:
                result = await session.run(
                    _NEO4J_CONCEPTS,
                    documents=sorted(allowed_docs),
                    refs=sorted(concept_keys),
                )
                async for row in result:
                    doc_id = str(row["document"])
                    key = row["key"]
                    if (doc_id, key) not in allowed_pairs:
                        continue
                    concepts.append(
                        FestivalConceptContext(
                            concept_id=key,
                            name=row["name"] or "",
                            definition=row["definition"] or "",
                            confusions=tuple(row["confusions"] or ()),
                            conditions=tuple(row["conditions"] or ()),
                            exceptions=tuple(row["exceptions"] or ()),
                            document_id=doc_id,
                        )
                    )
                    for chunk_raw in row["chunks"] or ():
                        chunk_id = _parse_int_id(str(chunk_raw))
                        if chunk_id is not None:
                            chunk_pairs.add((int(doc_id), chunk_id))

        evidence: list[FestivalEvidenceChunk] = []
        seen_locators: set[str] = set()

        async with self._connection() as conn:
            if chunk_pairs:
                documents, chunks = zip(*sorted(chunk_pairs))
                cursor = await conn.execute(_EVIDENCE_BY_CHUNKS, (list(documents), list(chunks)))
                async for doc, locator, page, start, end, heading, paragraph, content in cursor:
                    doc_str = str(doc)
                    locator_str = str(locator)
                    if doc_str in allowed_docs and locator_str not in seen_locators and content and content.strip():
                        seen_locators.add(locator_str)
                        position = _location(page, start, end, heading, paragraph) or f"원문 위치 {locator_str}"
                        evidence.append(FestivalEvidenceChunk(doc_str, locator_str, position, content))

            if not evidence:
                cursor = await conn.execute(_EVIDENCE_BY_SUBTOPICS, (numeric_subtopics, numeric_subtopics))
                async for doc, locator, page, start, end, heading, paragraph, content in cursor:
                    doc_str = str(doc)
                    locator_str = str(locator)
                    if doc_str in allowed_docs and locator_str not in seen_locators and content and content.strip():
                        seen_locators.add(locator_str)
                        position = _location(page, start, end, heading, paragraph) or f"원문 위치 {locator_str}"
                        evidence.append(FestivalEvidenceChunk(doc_str, locator_str, position, content))

            bingo_fallback_terms: list[BingoFallbackTerm] = []
            if include_bingo_fallback:
                numeric_game_id = _parse_int_id(game_id)
                cursor = await conn.execute(
                    _BINGO_NOTE_FALLBACK,
                    (numeric_subtopics, numeric_subtopics, numeric_game_id, numeric_game_id),
                )
                prioritized: list[tuple[int, BingoFallbackTerm]] = []
                async for doc, locator, page, start, end, heading, paragraph, _btype, payload, excerpt, prio in cursor:
                    pair = _extract_term_definition(payload, excerpt)
                    if pair is None:
                        continue
                    term, definition = pair
                    doc_str = str(doc)
                    locator_str = str(locator)
                    position = _location(page, start, end, heading, paragraph) or f"원문 위치 {locator_str}"
                    prioritized.append(
                        (int(prio), BingoFallbackTerm(term, definition, doc_str, locator_str, position))
                    )
                prioritized.sort(key=lambda item: item[0])
                bingo_fallback_terms.extend(term for _, term in prioritized[:30])

                if numeric_game_id is not None:
                    cursor = await conn.execute(_BINGO_SOLVED_QUESTION_FALLBACK, (numeric_game_id,))
                    async for doc, locator, page, start, end, heading, paragraph, prompt, model_answer in cursor:
                        term_text = (prompt or "").strip()[:80]
                        def_text = (model_answer or "").strip()[:300]
                        if not term_text or not def_text or term_text == def_text:
                            continue
                        doc_str = str(doc)
                        locator_str = str(locator)
                        position = _location(page, start, end, heading, paragraph) or f"원문 위치 {locator_str}"
                        bingo_fallback_terms.append(
                            BingoFallbackTerm(term_text, def_text, doc_str, locator_str, position)
                        )

        return FestivalContext(
            evidence=evidence,
            concepts=concepts,
            bingo_fallback_terms=bingo_fallback_terms,
        )


class InMemoryFestivalContextRepository:
    """DB 없이 단위·계약 테스트에서 사용하는 메모리 구현."""

    def __init__(
        self,
        evidence: Sequence[FestivalEvidenceChunk] = (),
        concepts: Sequence[FestivalConceptContext] = (),
        *,
        subtopic_locators: dict[str, Sequence[str]] | None = None,
        bingo_fallback_terms: Sequence[BingoFallbackTerm] = (),
    ):
        self._evidence = list(evidence)
        self._concepts = list(concepts)
        self._subtopic_locators = {
            subtopic_id: set(locators) for subtopic_id, locators in (subtopic_locators or {}).items()
        }
        self._bingo_fallback_terms = list(bingo_fallback_terms)

    async def load_context(
        self,
        game_id: str,
        subtopic_ids: Sequence[str],
        *,
        include_bingo_fallback: bool = False,
    ) -> FestivalContext:
        if not subtopic_ids:
            return FestivalContext()

        if self._subtopic_locators:
            wanted = set().union(*(self._subtopic_locators.get(sid, set()) for sid in subtopic_ids))
            evidence = [chunk for chunk in self._evidence if chunk.locator_id in wanted]
        else:
            evidence = list(self._evidence)

        allowed_docs = {chunk.document_id for chunk in evidence}
        concepts = [
            concept
            for concept in self._concepts
            if concept.document_id is None or concept.document_id in allowed_docs
        ]
        fallback_terms = list(self._bingo_fallback_terms) if include_bingo_fallback else []
        return FestivalContext(
            evidence=evidence,
            concepts=concepts,
            bingo_fallback_terms=fallback_terms,
        )
