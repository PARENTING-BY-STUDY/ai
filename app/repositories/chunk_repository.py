"""AI-API-002 · 개념 추출에 쓸 원문 청크 조회 저장소

명세(DEC-AI-001): FastAPI는 documentId에 대응하는 공통 자료의 원문 위치(tbl_source_locator)를 통해
locator_id로 연결된 청크 본문(tbl_source_chunk)을 PostgreSQL에서 직접 조회한다.

"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from psycopg import AsyncConnection


@dataclass(frozen=True)
class SourceChunk:
    """개념 추출에 필요한 청크 정보. 임베딩 벡터는 필요 없어서 읽지 않는다."""

    chunk_id: str  # tbl_source_chunk의 ID. LLM 출력의 근거(chunk_ids)와 이 값을 대조한다.
    content: str  # 청크 본문(사용자 자료 원문). 로그에 남기지 않는다.
    # 원문 위치의 제목(tbl_source_locator.heading). 원 단원 경계를 정할 때 쓴다.
    # PDF는 제목 칸을 채우지 않으므로 None이다. 이때는 모델이 표시한 단원 경계를 쓴다.
    heading: str | None = None


class ChunkRepository(Protocol):
    """서비스는 이 인터페이스에만 의존한다. 테스트에서는 메모리 구현으로 바꿔 끼운다."""

    def processing_attempt(self, document_id: str, source_attempt_id: str) -> AbstractAsyncContextManager[bool]:
        """그래프 저장 동안 해당 자료의 개념 추출 시도가 유효한지 확인하고 잠금을 유지한다."""
        ...

    async def find_chunks(self, document_id: str) -> list[SourceChunk] | None:
        """자료의 청크를 원문 순서대로 돌려준다.

        - 자료 자체가 없으면 None → 404 DOCUMENT_NOT_FOUND
        - 자료는 있는데 청크가 없으면 [] → 422 AI_INPUT_UNPROCESSABLE
        두 경우를 구분해야 Spring이 재시도 여부(DOC-009)를 판단할 수 있다.
        """
        ...


# 예를 들어 자료 50의 3쪽을 두 조각으로 나눴다면 위치 하나에 청크 두 개가 연결된다.
# s는 자료, l은 원문 위치(쪽·줄·문단), c는 그 위치에서 잘라 낸 본문 조각이다.
# LEFT JOIN은 연결된 위치나 청크가 없어도 자료 행을 남긴다. 아래의 404/422 구분에 필요하다.
# 같은 위치에 청크가 여러 개면 마지막 정렬 기준인 chunk_id로 읽는 순서를 일정하게 유지한다.
_SOURCE_CHUNKS = """
SELECT c.chunk_id, c.chunk_text, l.heading
FROM public.tbl_source AS s
LEFT JOIN public.tbl_source_locator AS l ON l.source_id = s.source_id
LEFT JOIN public.tbl_source_chunk AS c ON c.locator_id = l.locator_id
WHERE s.source_id = %s
ORDER BY l.page_no, l.line_start, l.paragraph_no, l.locator_id, c.chunk_id
"""


_LOCK_PROCESSING_ATTEMPT = """
SELECT 1
FROM public.tbl_source s
JOIN public.tbl_source_processing_attempt a ON a.source_id = s.source_id
WHERE s.source_id = %s AND a.source_attempt_id = %s
  AND a.stage_code = 'CONCEPT_EXTRACTION' AND a.status_code = 'PROCESSING'
FOR NO KEY UPDATE OF s, a
"""


class PostgresChunkRepository:
    def __init__(self, connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]]):
        # Callable[[], ...]는 인수 없이 호출하는 함수다. 저장소는 필요할 때 이 함수로 연결을 빌린다.
        self._connection = connection

    @asynccontextmanager
    async def processing_attempt(self, document_id: str, source_attempt_id: str) -> AsyncIterator[bool]:
        # 헤더는 attempt_no가 아닌 source_attempt_id다. 최신 시도 판정은 Spring이 상태로 관리한다.
        if (not source_attempt_id.isascii() or not source_attempt_id.isdecimal()
                or len(source_attempt_id) > 19 or int(source_attempt_id) > 2**63 - 1):
            yield False
            return
        # 최초 저장도 직렬화하고, 검사 직후 Spring이 시도를 FAILED로 바꾸는 경합을 막는다.
        # LLM 호출은 이미 끝난 상태이며 Neo4j 커밋 또는 롤백 직후 두 행의 잠금을 해제한다.
        async with self._connection() as connection, connection.transaction():
            cursor = await connection.execute(_LOCK_PROCESSING_ATTEMPT, (int(document_id), int(source_attempt_id)))
            yield await cursor.fetchone() is not None

    async def find_chunks(self, document_id: str) -> list[SourceChunk] | None:
        # Spring은 자료 번호를 문자열로 보내고 PostgreSQL은 BIGINT로 비교한다.
        # 예를 들어 "050"과 "50"은 정수로 바꾸면 같지만 Neo4j 문자열 키로는 서로 다르다.
        # 숫자 형식과 자릿수를 먼저 확인한 뒤 정수로 변환해 다시 쓴 값이 원래 표기와 같은지 본다.
        if not document_id.isascii() or not document_id.isdecimal() or len(document_id) > 19:
            return None
        source_id = int(document_id)
        # 19자리 숫자 중에도 부호 있는 64비트 정수의 최댓값을 넘는 값이 있다.
        if source_id > 2**63 - 1 or str(source_id) != document_id:
            return None
        async with self._connection() as connection:
            # %s 자리는 드라이버가 채운다. (source_id,)의 쉼표는 값 하나짜리 튜플을 만든다.
            cursor = await connection.execute(_SOURCE_CHUNKS, (source_id,))
            # 연결을 반납하기 전에 결과를 모두 읽어 둔다. 이후 모델은 이 목록만 사용한다.
            rows = await cursor.fetchall()
        # 조회 결과가 []이면 자료 자체가 없으므로 서비스에 None을 돌려준다(404).
        # [(None, None)]이면 자료는 있다. 아래에서 빈 청크 행을 빼면 []가 되어 서비스가 422를 반환한다.
        if not rows:
            return None
        # 실제 청크 번호는 문자열로 맞춰 모델이 반환한 chunk_ids와 비교한다. (AI-API-002)
        return [
            SourceChunk(str(key), content, heading)
            for key, content, heading in rows
            if key is not None
        ]


class InMemoryChunkRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현."""

    def __init__(self, documents: dict[str, list[SourceChunk]] | None = None):
        # documents: { documentId: [청크, ...] }
        self._documents = dict(documents or {})

    @asynccontextmanager
    async def processing_attempt(self, document_id: str, source_attempt_id: str) -> AsyncIterator[bool]:
        # 메모리 테스트에는 Spring 시도 테이블이 없다. 상태 전환은 실제 DB 통합 테스트로 검증한다.
        yield document_id in self._documents

    async def find_chunks(self, document_id: str) -> list[SourceChunk] | None:
        chunks = self._documents.get(document_id)
        # 호출한 쪽이 목록을 바꿔도 저장된 원본이 바뀌지 않도록 복사해서 돌려준다.
        return None if chunks is None else list(chunks)
