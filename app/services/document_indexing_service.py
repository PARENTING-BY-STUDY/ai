"""AI-API-001 원문 분할 및 임베딩 서비스.

validate_request: 접수 전 검사. 실패하면 라우터가 HTTP 오류로 응답한다.
index_document: 접수 후 처리. worker가 백그라운드에서 호출한다.

재시도는 Spring이 한다(DOC-009, 503만).
"""

import asyncio
from collections.abc import Callable
from typing import Protocol

from app.chunking.splitter import split_source_texts
from app.core.logging import logger
from app.loaders.file_storage import FileStorage
from app.loaders.pdf_loader import load_pdf
from app.loaders.source_text import SourceText, UnreadableSourceError
from app.repositories.source_repository import AttemptMismatchError, SourceRepository

# 형식별 추출기. 여기에 없는 형식은 접수 전에 422로 막는다.
_LOADERS: dict[str, Callable[[bytes], list[SourceText]]] = {"PDF": load_pdf}

# 임베딩 한 번에 보내는 청크 수
EMBEDDING_BATCH_SIZE = 100

# 실패 기록에 남기는 사유. 외부 오류 문구는 원문이 섞일 수 있어 쓰지 않는다.
FILE_NOT_FOUND_REASON = "원본 파일을 찾을 수 없습니다."
FILE_READ_FAILED_REASON = "원본 파일을 읽지 못했습니다."
EMBEDDING_FAILED_REASON = "임베딩 생성에 실패했습니다."
STORAGE_FAILED_REASON = "청크 저장소 처리에 실패했습니다."


class DocumentEmbedder(Protocol):
    """임베딩 규격. 실제 구현은 EmbeddingClient."""

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class DocumentIndexingError(Exception):
    """처리 오류. 라우터는 HTTP 응답으로, worker는 실패 기록으로 쓴다."""

    def __init__(self, status_code: int, business_code: str, message: str, reason: str | None = None):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message
        # 실패 기록(failure_reason)에 남길 사유. 정해 둔 문구만 쓴다.
        self.reason = reason or message

    @classmethod
    def invalid_input(cls):
        return cls(400, "INVALID_INPUT", "입력값을 확인해 주세요.")

    @classmethod
    def document_not_found(cls, reason: str | None = None):
        return cls(404, "DOCUMENT_NOT_FOUND", "자료를 찾을 수 없습니다.", reason)

    @classmethod
    def unprocessable(cls, reason: str | None = None):
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.", reason)

    @classmethod
    def unavailable(cls, reason: str | None = None):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.", reason)


class DocumentIndexingService:
    """원문 분할·임베딩의 검사와 처리 순서. 실제 작업은 저장소·파일·임베딩 도구에 맡긴다."""

    def __init__(self, sources: SourceRepository, storage: FileStorage, embedder: DocumentEmbedder):
        self.sources = sources
        self.storage = storage
        self.embedder = embedder

    async def validate_request(self, document_id: str, file_ref: str, source_attempt_id: str) -> str:
        """접수 전 검사. 통과하면 자료 형식을 돌려주고, 아닐 시 DocumentIndexingError."""
        # 라우터가 숫자만 통과시키므로 int()는 실패하지 않는다.
        source_id, attempt_id = int(document_id), int(source_attempt_id)

        # ---------- 1) 자료·시도 확인 ----------
        try:
            file_format = await self.sources.find_file_format(source_id)
            is_my_attempt = await self.sources.has_processing_attempt(source_id, attempt_id)
        except Exception as error:
            logger.exception("접수 전 조회 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable() from error
        if file_format is None:
            raise DocumentIndexingError.document_not_found()
        # 내 시도가 아니면 결과를 기록할 수 없어 임베딩 전에 거절한다. (저장 때 다시 확인)
        if not is_my_attempt:
            raise DocumentIndexingError.invalid_input()
        if file_format not in _LOADERS:
            raise DocumentIndexingError.unprocessable()

        # ---------- 2) 원본 파일 확인 ----------
        try:
            await asyncio.to_thread(self.storage.check_file, file_ref)
        except FileNotFoundError as error:
            raise DocumentIndexingError.document_not_found() from error
        except Exception as error:
            # 공유 폴더가 없는 경우 등
            logger.exception("원본 파일 확인 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable() from error
        return file_format

    async def index_document(
        self, document_id: str, file_ref: str, source_attempt_id: str, file_format: str
    ) -> int:
        """접수 후 처리. 저장한 청크 수를 돌려준다(건너뛰면 0).

        실패: 단계별 오류는 DocumentIndexingError(실패 기록),
        내 시도가 아니면 AttemptMismatchError(기록하지 않음).
        """
        source_id, attempt_id = int(document_id), int(source_attempt_id)

        # ---------- 1) 재요청 건너뛰기 ----------
        try:
            if await self.sources.has_chunks(source_id):
                await self.sources.mark_completed(source_id, attempt_id)
                return 0
        except AttemptMismatchError:
            raise
        except Exception as error:
            logger.exception("청크 확인 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable(STORAGE_FAILED_REASON) from error

        # ---------- 2) 파일 읽기 ----------
        try:
            data = await asyncio.to_thread(self.storage.read_file, file_ref)
        except FileNotFoundError as error:
            # 접수 뒤에 파일이 지워진 경우
            raise DocumentIndexingError.document_not_found(FILE_NOT_FOUND_REASON) from error
        except Exception as error:
            # 권한·디스크 오류, 공유 폴더 없음 등 일시적일 수 있는 오류
            logger.exception("원본 파일 읽기 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable(FILE_READ_FAILED_REASON) from error

        # ---------- 3) 텍스트 추출 ----------
        try:
            sources = await asyncio.to_thread(_LOADERS[file_format], data)
        except UnreadableSourceError as error:
            # loader가 정해 둔 문구(암호·손상·텍스트 없음)만 담고 있다.
            raise DocumentIndexingError.unprocessable(str(error)) from error

        # ---------- 4) 청크 분할 ----------
        chunks = split_source_texts(sources)

        # ---------- 5) 임베딩 ----------
        try:
            vectors = await self._embed([chunk.text for chunk in chunks])
        except Exception as error:
            logger.exception("임베딩 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable(EMBEDDING_FAILED_REASON) from error

        # ---------- 6) 저장 + 완료 기록 ----------
        try:
            await self.sources.save_chunks(source_id, attempt_id, chunks, vectors)
        except AttemptMismatchError:
            raise
        except Exception as error:
            logger.exception("청크 저장 실패 documentId=%s", document_id)
            raise DocumentIndexingError.unavailable(STORAGE_FAILED_REASON) from error
        return len(chunks)

    async def _embed(self, texts: list[str]) -> list[list[float]]:
        """청크를 묶음별로 임베딩해 원문 순서대로 돌려준다."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            vectors.extend(await self.embedder.embed_documents(texts[start:start + EMBEDDING_BATCH_SIZE]))
        return vectors