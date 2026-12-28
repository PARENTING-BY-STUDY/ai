"""AI-API-008 · 주관식 추가 문항에 쓸 노트 칸 조회 저장소

요청에는 번호만 오므로 문항의 재료를 직접 찾아야 한다.
- 노트 칸: 이 파일에서 PostgreSQL을 조회한다. AI-API-003이 저장한 칸이다.
- 근거 원문·개념 정보: AI-API-003의 DbLearningContextRepository를 그대로 쓴다.

읽기만 한다. 만든 문항을 저장하는 일은 Spring이 맡는다. (DEC-AI-017)
"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from psycopg import AsyncConnection


@dataclass(frozen=True)
class StoredNoteBlock:
    """이미 저장된 정리 노트 칸 1개."""

    block_id: str
    type: str
    content: str
    locator_ids: frozenset[str]  # 이 칸의 근거로 저장된 원문 위치 번호


class SubjectiveQuestionRepository(Protocol):
    """서비스는 이 규격에만 의존한다. 테스트에서는 DB 없는 가짜로 바꿔 끼운다."""

    async def find_note_blocks(
        self, document_id: str, subtopic_id: str, concept_id: str
    ) -> list[StoredNoteBlock] | None:
        """소주제의 노트 칸을 칸 순서대로 돌려준다.

        소주제가 그 자료에 속하지 않거나 개념이 소주제에 등록되지 않았으면 None.
        연결은 맞지만 쓸 수 있는 칸이 없으면 [].
        """
        ...


# 자료 - 소주제 - 개념이 실제로 이어져 있는지 확인한다. (DEC-AI-015)
_IS_LINKED = """
SELECT EXISTS (
    SELECT 1
    FROM public.tbl_subtopic t
    JOIN public.tbl_subtopic_concept c ON c.subtopic_id = t.subtopic_id
    WHERE t.subtopic_id = %s AND t.source_id = %s AND c.concept_key = %s
)
"""

# 근거 위치가 같은 자료의 것인지도 함께 확인한다. 근거나 내용이 없는 칸은 문항과 연결할 수 없어 뺀다.
# 근거 문장이 비어 있거나 공백뿐이면 근거로 치지 않는다. 백엔드의 정리 노트 조회와 같은 기준이다. (DOC-API-015)
_NOTE_BLOCKS = """
SELECT b.block_id, b.block_type, b.render_payload ->> 'content', array_agg(l.locator_id)
FROM public.tbl_note_block b
JOIN public.tbl_note_block_evidence e ON e.block_id = b.block_id AND e.evidence_excerpt ~ '[^[:space:]]'
JOIN public.tbl_source_locator l ON l.locator_id = e.locator_id AND l.source_id = %s
WHERE b.subtopic_id = %s AND b.render_payload ->> 'content' ~ '[^[:space:]]'
GROUP BY b.block_id
ORDER BY b.block_no
"""


class DbSubjectiveQuestionRepository:
    def __init__(self, connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]]):
        # 연결을 직접 들고 있지 않고 조회할 때만 빌린다. LLM을 기다리는 동안 연결을 차지하지 않기 위해서다.
        self._connection = connection

    async def find_note_blocks(
        self, document_id: str, subtopic_id: str, concept_id: str
    ) -> list[StoredNoteBlock] | None:
        source, subtopic = int(document_id), int(subtopic_id)
        async with self._connection() as conn:
            linked = await (await conn.execute(_IS_LINKED, (subtopic, source, concept_id))).fetchone()
            if not linked[0]:
                return None
            cursor = await conn.execute(_NOTE_BLOCKS, (source, subtopic))
            return [
                StoredNoteBlock(str(block_id), block_type, content, frozenset(map(str, locators)))
                async for block_id, block_type, content, locators in cursor
            ]
