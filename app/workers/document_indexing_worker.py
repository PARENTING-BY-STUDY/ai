"""AI-API-001 · 원문 분할 및 임베딩 백그라운드 실행"""

from typing import Protocol

from app.core.logging import logger
from app.repositories.source_repository import COMPLETED, FAILED, AttemptMismatchError, SourceRepository
from app.services.document_indexing_service import DocumentIndexingError, DocumentIndexingService

# 예상하지 못한 오류(코드 버그 등)의 실패 코드·사유. 503이 아니라 재시도되지 않는다.
INTERNAL_ERROR_CODE = "INTERNAL_SERVER_ERROR"
INTERNAL_ERROR_REASON = "처리 중 예상하지 못한 오류가 발생했습니다."


class DocumentCallbackSender(Protocol):
    """콜백 규격. 실제 전송은 AI-API-006 작업에서 만든다."""

    async def send_indexing_result(
        self, document_id: str, source_attempt_id: str, status: str, failure_code: str | None
    ) -> None: ...


class DocumentIndexingWorker:
    """202 응답 뒤 서비스를 실행하고, 실패를 기록한 뒤 콜백한다."""

    def __init__(
        self,
        service: DocumentIndexingService,
        sources: SourceRepository,
        callback: DocumentCallbackSender | None = None,
    ):
        self.service = service
        self.sources = sources
        # TODO(AI-API-006): 콜백 전송을 만든 뒤 연결한다. 그 전까지는 None이다.
        self.callback = callback

    async def run(self, document_id: str, file_ref: str, source_attempt_id: str, file_format: str) -> None:
        """BackgroundTasks가 부른다. 예외를 밖으로 내지 않는다."""
        try:
            await self.service.index_document(document_id, file_ref, source_attempt_id, file_format)
        except AttemptMismatchError:
            # 끝났거나 다른 자료의 시도. 기록할 행이 없어 콜백도 보내지 않는다.
            logger.warning("처리 중인 시도가 아니라 결과를 버림 documentId=%s", document_id)
            return
        except DocumentIndexingError as error:
            logger.warning("처리 실패 documentId=%s code=%s", document_id, error.business_code)
            await self._fail(document_id, source_attempt_id, error.business_code, error.reason)
            return
        except Exception:
            logger.exception("예상하지 못한 처리 오류 documentId=%s", document_id)
            await self._fail(document_id, source_attempt_id, INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON)
            return
        # 완료 기록은 서비스가 이미 했다.
        await self._send(document_id, source_attempt_id, COMPLETED, None)

    async def _fail(self, document_id: str, source_attempt_id: str, failure_code: str, failure_reason: str) -> None:
        """실패를 DB에 먼저 기록한 뒤 콜백한다. 기록하지 못하면 콜백하지 않는다."""
        try:
            await self.sources.mark_failed(int(document_id), int(source_attempt_id), failure_code, failure_reason)
        except AttemptMismatchError:
            logger.warning("처리 중인 시도가 아니라 실패를 기록하지 않음 documentId=%s", document_id)
            return
        except Exception:
            # 시도 행은 PROCESSING에 남는다. Spring 배치가 정리한다.
            logger.exception("실패 기록 실패 documentId=%s", document_id)
            return
        await self._send(document_id, source_attempt_id, FAILED, failure_code)

    async def _send(self, document_id: str, source_attempt_id: str, status: str, failure_code: str | None) -> None:
        """콜백을 보낸다. 실패해도 결과는 DB에 있어 Spring 배치가 찾는다."""
        if self.callback is None:
            logger.info("콜백 미연결 documentId=%s status=%s", document_id, status)
            return
        try:
            await self.callback.send_indexing_result(document_id, source_attempt_id, status, failure_code)
        except Exception:
            logger.exception("콜백 전송 실패 documentId=%s", document_id)