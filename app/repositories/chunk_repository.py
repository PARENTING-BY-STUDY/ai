"""AI-API-002 · 개념 추출에 쓸 원문 청크 조회 저장소

명세(DEC-AI-001): FastAPI는 documentId에 대응하는 공통 자료의 원문 위치(tbl_source_locator)를 통해
locator_id로 연결된 청크 본문(tbl_source_chunk)을 PostgreSQL에서 직접 조회한다.

아직 DB가 없으므로 인터페이스(Protocol)와 메모리 구현만 둔다.
PostgreSQL 구현은 AI-API-001(원문 분할·임베딩)의 테이블 구조가 develop에 merge된 뒤 추가한다.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class SourceChunk:
    """개념 추출에 필요한 청크 정보. 임베딩 벡터는 필요 없어서 읽지 않는다."""

    chunk_id: str  # tbl_source_chunk의 ID. LLM 출력의 근거(chunk_ids)와 이 값을 대조한다.
    content: str  # 청크 본문(사용자 자료 원문). 로그에 남기지 않는다.


class ChunkRepository(Protocol):
    """서비스는 이 인터페이스에만 의존한다. 테스트에서는 메모리 구현으로 바꿔 끼운다."""

    async def find_chunks(self, document_id: str) -> list[SourceChunk] | None:
        """자료의 청크를 원문 순서대로 돌려준다.

        - 자료 자체가 없으면 None → 404 DOCUMENT_NOT_FOUND
        - 자료는 있는데 청크가 없으면 [] → 422 AI_INPUT_UNPROCESSABLE
        두 경우를 구분해야 Spring이 재시도 여부(DOC-009)를 판단할 수 있다.
        """
        ...


class InMemoryChunkRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현."""

    def __init__(self, documents: dict[str, list[SourceChunk]] | None = None):
        # documents: { documentId: [청크, ...] }
        self._documents = dict(documents or {})

    async def find_chunks(self, document_id: str) -> list[SourceChunk] | None:
        chunks = self._documents.get(document_id)
        # 호출한 쪽이 목록을 바꿔도 저장된 원본이 바뀌지 않도록 복사해서 돌려준다.
        return None if chunks is None else list(chunks)
