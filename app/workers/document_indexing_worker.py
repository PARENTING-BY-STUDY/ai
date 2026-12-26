"""자료 색인 백그라운드 실행 (AI-API-001)"""

from typing import Protocol

from app.core.logging import logger
from app.repositories.source_repository import COMPLETED, FAILED, AttemptMismatchError, SourceRepository
from app.services.document_indexing_service import DocumentIndexingError, DocumentIndexingService

# 예상하지 못한 오류의 실패 코드와 사유 (자동 재시도 제외)
INTERNAL_ERROR_CODE = "INTERNAL_SERVER_ERROR"
INTERNAL_ERROR_REASON = "처리 중 예상하지 못한 오류가 발생했습니다."


class DocumentCallbackSender(Protocol):
    """콜백 전송 인터페이스 (구현 클래스: SpringClient)"""

    async def send_indexing_result(
        self, document_id: str, source_attempt_id: str, status: str, failure_code: str | None
    ) -> None: ...


class DocumentIndexingWorker:
    """자료 색인 결과를 DB에 저장 후 Spring에 콜백"""

    def __init__(
        self,
        service: DocumentIndexingService,
        sources: SourceRepository,
        callback: DocumentCallbackSender | None = None,
    ):
        self.service = service
        self.sources = sources
        # AI_SERVICE_TOKEN이 없을 시 None (콜백 생략)
        self.callback = callback

    async def run(self, document_id: str, file_ref: str, source_attempt_id: str, file_format: str) -> None:
        """202 응답 후 백그라운드에서 색인 실행 (예외를 밖으로 던지지 않음)"""
        try:
            await self.service.index_document(document_id, file_ref, source_attempt_id, file_format)
        except AttemptMismatchError:
            # 이미 끝났거나 자료 번호가 다른 작업은 저장과 콜백 생략
            logger.warning("색인 결과 저장 생략: 처리 중인 작업 없음 documentId=%s", document_id)
            return
        except DocumentIndexingError as error:
            logger.warning("처리 실패 documentId=%s code=%s", document_id, error.business_code)
            await self._fail(document_id, source_attempt_id, error.business_code, error.reason)
            return
        except Exception:
            logger.exception("예상하지 못한 처리 오류 documentId=%s", document_id)
            await self._fail(document_id, source_attempt_id, INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON)
            return
        # 완료 상태는 DocumentIndexingService에서 저장
        await self._send(document_id, source_attempt_id, COMPLETED, None)

    async def _fail(self, document_id: str, source_attempt_id: str, failure_code: str, failure_reason: str) -> None:
        """실패 시 DB에 저장 후 콜백 (저장 실패 시 콜백 생략)"""
        try:
            await self.sources.mark_failed(int(document_id), int(source_attempt_id), failure_code, failure_reason)
        except AttemptMismatchError:
            logger.warning("실패 저장 생략: 처리 중인 작업 없음 documentId=%s", document_id)
            return
        except Exception:
            # PROCESSING으로 남은 작업은 Spring에서 정리
            logger.exception("실패 기록 실패 documentId=%s", document_id)
            return
        await self._send(document_id, source_attempt_id, FAILED, failure_code)

    async def _send(self, document_id: str, source_attempt_id: str, status: str, failure_code: str | None) -> None:
        """콜백 전송 (전송 실패 시 Spring이 DB에서 결과 확인)"""
        if self.callback is None:
            logger.info("콜백 미연결 documentId=%s status=%s", document_id, status)
            return
        try:
            await self.callback.send_indexing_result(document_id, source_attempt_id, status, failure_code)
        except Exception:
            logger.exception("콜백 전송 중단 documentId=%s", document_id)