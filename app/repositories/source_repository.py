"""AI-API-001 · 원문 위치·청크 저장과 처리 결과 기록 저장소"""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from pgvector import Vector
from psycopg import AsyncConnection

from app.loaders.source_text import SourceText

# 이 저장소가 결과를 기록하는 처리 단계
INDEXING_STAGE = "INDEXING"
PROCESSING = "PROCESSING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"


class AttemptMismatchError(Exception):
    """시도 번호가 이 자료의 처리 중인 INDEXING 시도가 아닐 때 발생한다. 이때는 아무것도 저장하지 않는다."""


class SourceRepository(Protocol):
    """저장소 규격. 서비스는 이 규격만 보고, 실제는 DB 구현·테스트는 메모리 구현을 쓴다.

    기록 함수 3개(save_chunks, mark_completed, mark_failed)는 처리 중인 INDEXING 시도가
    아니면 AttemptMismatchError를 내고 아무것도 저장하지 않는다.
    """

    async def find_file_format(self, source_id: int) -> str | None:
        """자료 형식(PDF 등)을 돌려준다. 자료가 없으면 None."""
        ...

    async def has_chunks(self, source_id: int) -> bool:
        """청크가 이미 있으면 True. 재요청은 새로 만들지 않고 건너뛴다."""
        ...

    async def has_processing_attempt(self, source_id: int, source_attempt_id: int) -> bool:
        """이 자료의 처리 중인 INDEXING 시도면 True. 접수 전에 확인한다."""
        ...

    async def save_chunks(
        self, source_id: int, source_attempt_id: int, chunks: list[SourceText], vectors: list[list[float]]
    ) -> None:
        """위치·청크·벡터를 원문 순서대로 저장하고 완료를 기록한다. 한 트랜잭션이다.

        청크와 벡터 개수가 다르면 ValueError.
        """
        ...

    async def mark_completed(self, source_id: int, source_attempt_id: int) -> None:
        """저장 없이 완료만 기록한다. 건너뛸 때 쓴다."""
        ...

    async def mark_failed(
        self, source_id: int, source_attempt_id: int, failure_code: str, failure_reason: str
    ) -> None:
        """실패 코드와 사유를 기록한다. 사유에 사용자 원문을 넣지 않는다."""
        ...

    async def fail_all_processing(self, failure_code: str, failure_reason: str) -> list[tuple[int, int]]:
        """처리 중인 색인 작업 전체를 실패로 저장하고 (자료 번호, 작업 번호) 목록 반환 (서버 시작 시에만 호출)"""
        ...

# 자료 형식 조회.
_FIND_FILE_FORMAT = "SELECT file_format FROM public.tbl_source WHERE source_id = %s"

# 청크 유무. 청크엔 source_id가 없어 위치를 거쳐 찾는다.
_HAS_CHUNKS = """
SELECT EXISTS (
    SELECT 1
    FROM public.tbl_source_locator l
    JOIN public.tbl_source_chunk c ON c.locator_id = l.locator_id
    WHERE l.source_id = %s
)
"""

# 처리 중인 내 INDEXING 시도인지. 조건은 _FINISH_ATTEMPT의 WHERE와 같다.
_HAS_PROCESSING_ATTEMPT = """
SELECT EXISTS (
    SELECT 1
    FROM public.tbl_source_processing_attempt
    WHERE source_attempt_id = %s AND source_id = %s AND stage_code = %s AND status_code = %s
)
"""

# 처리 중인 내 INDEXING 시도만 기록, 끝난 시도는 덮어쓰지 않는다.
_FINISH_ATTEMPT = """
UPDATE public.tbl_source_processing_attempt
SET status_code = %s, failure_code = %s, failure_reason = %s, finished_at = CURRENT_TIMESTAMP
WHERE source_attempt_id = %s AND source_id = %s AND stage_code = %s AND status_code = %s
"""

# 처리 중인 색인 작업 전체를 실패로 저장하고 콜백에 쓸 번호 반환
_FAIL_ALL_PROCESSING = """
UPDATE public.tbl_source_processing_attempt
SET status_code = %s, failure_code = %s, failure_reason = %s, finished_at = CURRENT_TIMESTAMP
WHERE stage_code = %s AND status_code = %s
RETURNING source_id, source_attempt_id
"""

# 위치를 넣고 새 locator_id를 받는다.
_INSERT_LOCATOR = """
INSERT INTO public.tbl_source_locator (source_id, page_no, line_start, line_end, heading, paragraph_no)
VALUES (%s, %s, %s, %s, %s, %s)
RETURNING locator_id
"""

# 청크를 넣는다. chunk_id 순서 = 원문 순서.
_INSERT_CHUNK = """
INSERT INTO public.tbl_source_chunk (locator_id, chunk_text, embedding)
VALUES (%s, %s, %s)
"""


async def _finish_attempt(
    conn: AsyncConnection,
    source_id: int,
    source_attempt_id: int,
    status: str,
    failure_code: str | None = None,
    failure_reason: str | None = None,
) -> None:
    """시도 행에 결과 기록. 커밋은 호출한 함수의 트랜잭션에서 한다."""
    cursor = await conn.execute(
        _FINISH_ATTEMPT,
        (status, failure_code, failure_reason, source_attempt_id, source_id, INDEXING_STAGE, PROCESSING),
    )
    # 바뀐 행이 없을 시 내 작업 행이 아니거나 이미 끝난 시도로 트랜잭션 전체를 되돌린다.
    if cursor.rowcount == 0:
        raise AttemptMismatchError("처리 중인 INDEXING 시도를 찾을 수 없습니다.")


class DbSourceRepository:
    """PostgreSQL 구현. 값은 모두 매개변수로 넘긴다."""

    def __init__(self, connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]]):
        """DB 연결을 빌려주는 함수를 받아 둔다."""
        # pool.connection을 받는다. 쓸 때마다 빌리고 블록이 끝나면 반납한다.
        self._connection = connection

    async def find_file_format(self, source_id: int) -> str | None:
        """자료 형식 조회 ('PDF' / 없으면 None)"""
        async with self._connection() as conn:
            row = await (await conn.execute(_FIND_FILE_FORMAT, (source_id,))).fetchone()
            # 행이 없을 시 자료가 없는 것으로 간주한다.
            return row[0] if row else None

    async def has_chunks(self, source_id: int) -> bool:
        """청크가 이미 있는지 (True / False)"""
        async with self._connection() as conn:
            row = await (await conn.execute(_HAS_CHUNKS, (source_id,))).fetchone()
            # EXISTS는 항상 한 행(True/False)을 돌려준다.
            return row[0]

    async def has_processing_attempt(self, source_id: int, source_attempt_id: int) -> bool:
        """처리 중인 내 INDEXING 시도인지 (True / False)"""
        async with self._connection() as conn:
            row = await (
                await conn.execute(
                    _HAS_PROCESSING_ATTEMPT, (source_attempt_id, source_id, INDEXING_STAGE, PROCESSING)
                )
            ).fetchone()
            return row[0]

    async def save_chunks(
        self, source_id: int, source_attempt_id: int, chunks: list[SourceText], vectors: list[list[float]]
    ) -> None:
        """위치·청크·벡터 저장 + 완료 기록 (한 트랜잭션)"""
        # 청크와 벡터 개수가 다를 시 DB에 닿기 전에 멈춘다.
        pairs = list(zip(chunks, vectors, strict=True))
        # 한 트랜잭션. 중간에 오류가 나면 전부 되돌린다.
        async with self._connection() as conn, conn.transaction():
            # 내 시도인지 먼저 확인하여 아닐 시 청크를 넣기 전에 멈춘다.
            await _finish_attempt(conn, source_id, source_attempt_id, COMPLETED)
            # 원문 순서대로 넣는다.
            for chunk, vector in pairs:
                locator = chunk.locator
                cursor = await conn.execute(
                    _INSERT_LOCATOR,
                    (source_id, locator.page_no, locator.line_start, locator.line_end,
                     locator.heading, locator.paragraph_no),
                )
                (locator_id,) = await cursor.fetchone()
                # VECTOR(1536) 칸 형식으로 바꾼다.
                await conn.execute(_INSERT_CHUNK, (locator_id, chunk.text, Vector(vector)))

    async def mark_completed(self, source_id: int, source_attempt_id: int) -> None:
        """완료만 기록 (건너뛸 때)"""
        async with self._connection() as conn, conn.transaction():
            await _finish_attempt(conn, source_id, source_attempt_id, COMPLETED)

    async def mark_failed(
        self, source_id: int, source_attempt_id: int, failure_code: str, failure_reason: str
    ) -> None:
        """실패 기록 (코드 + 사유)"""
        # 결과를 먼저 기록한 뒤 콜백한다.
        async with self._connection() as conn, conn.transaction():
            await _finish_attempt(conn, source_id, source_attempt_id, FAILED, failure_code, failure_reason)

    async def fail_all_processing(self, failure_code: str, failure_reason: str) -> list[tuple[int, int]]:
        """처리 중인 색인 작업 전체를 실패로 저장 (코드 + 사유)"""
        async with self._connection() as conn, conn.transaction():
            cursor = await conn.execute(
                _FAIL_ALL_PROCESSING, (FAILED, failure_code, failure_reason, INDEXING_STAGE, PROCESSING)
            )
            return await cursor.fetchall()

@dataclass
class ProcessingAttempt:
    """테스트용 시도 행. DB 시도 행에서 결과 기록에 필요한 칸만 둔다."""

    source_id: int
    stage_code: str = INDEXING_STAGE
    status_code: str = PROCESSING
    failure_code: str | None = None
    failure_reason: str | None = None


class InMemorySourceRepository:
    """테스트용 저장소. DB 대신 dict에 저장하고, 규칙은 DB 구현과 같다."""

    def __init__(
        self,
        file_formats: dict[int, str] | None = None,
        attempts: dict[int, ProcessingAttempt] | None = None,
    ):
        """테스트에 쓸 자료 형식과 시도 행을 받아 둔다."""
        # { source_id: 'PDF' }. 복사해 두어 넘겨받은 원본은 바뀌지 않는다.
        self.file_formats = dict(file_formats or {})
        # { source_attempt_id: 시도 행 }
        self.attempts = dict(attempts or {})
        # { source_id: [(청크, 벡터), ...] } 저장한 순서가 곧 원문 순서다.
        self.chunks: dict[int, list[tuple[SourceText, list[float]]]] = {}

    async def find_file_format(self, source_id: int) -> str | None:
        """자료 형식 조회 ('PDF' / 없으면 None)"""
        return self.file_formats.get(source_id)

    async def has_chunks(self, source_id: int) -> bool:
        """청크가 이미 있는지 (True / False)"""
        # 목록이 없거나 비어 있으면 False.
        return bool(self.chunks.get(source_id))

    async def has_processing_attempt(self, source_id: int, source_attempt_id: int) -> bool:
        """처리 중인 내 INDEXING 시도인지 (True / False)"""
        return self._is_processing(source_id, source_attempt_id)

    async def save_chunks(
        self, source_id: int, source_attempt_id: int, chunks: list[SourceText], vectors: list[list[float]]
    ) -> None:
        """청크·벡터 저장 + 완료 기록"""
        # 청크와 벡터 개수가 다르면 저장하기 전에 멈춘다.
        pairs = list(zip(chunks, vectors, strict=True))
        # 시도 행 확인이 실패하면 청크를 하나도 넣지 않는다.
        self._finish(source_id, source_attempt_id, COMPLETED)
        self.chunks.setdefault(source_id, []).extend(pairs)

    async def mark_completed(self, source_id: int, source_attempt_id: int) -> None:
        """완료만 기록 (건너뛸 때)"""
        self._finish(source_id, source_attempt_id, COMPLETED)

    async def mark_failed(
        self, source_id: int, source_attempt_id: int, failure_code: str, failure_reason: str
    ) -> None:
        """실패 기록 (코드 + 사유)"""
        self._finish(source_id, source_attempt_id, FAILED, failure_code, failure_reason)

    async def fail_all_processing(self, failure_code: str, failure_reason: str) -> list[tuple[int, int]]:
        """처리 중인 색인 작업 전체를 실패로 저장 (코드 + 사유)"""
        interrupted = [
            (attempt.source_id, attempt_id)
            for attempt_id, attempt in self.attempts.items()
            if self._is_processing(attempt.source_id, attempt_id)
        ]
        for source_id, attempt_id in interrupted:
            self._finish(source_id, attempt_id, FAILED, failure_code, failure_reason)
        return interrupted

    def _finish(
        self,
        source_id: int,
        source_attempt_id: int,
        status: str,
        failure_code: str | None = None,
        failure_reason: str | None = None,
    ) -> None:
        """시도 행에 결과를 기록한다."""
        if not self._is_processing(source_id, source_attempt_id):
            raise AttemptMismatchError("처리 중인 INDEXING 시도를 찾을 수 없습니다.")
        attempt = self.attempts[source_attempt_id]
        attempt.status_code = status
        attempt.failure_code = failure_code
        attempt.failure_reason = failure_reason

    def _is_processing(self, source_id: int, source_attempt_id: int) -> bool:
        """처리 중인 내 INDEXING 시도인지. DB 구현의 WHERE 조건과 같다."""
        attempt = self.attempts.get(source_attempt_id)
        return (
            attempt is not None
            and attempt.source_id == source_id
            and attempt.stage_code == INDEXING_STAGE
            and attempt.status_code == PROCESSING
        )