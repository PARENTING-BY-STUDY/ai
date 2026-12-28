"""AI-API-003 · 소주제 학습 콘텐츠 생성 백그라운드 실행"""

from typing import Protocol

from app.core.logging import logger
from app.repositories.learning_content_repository import CONTENT_STAGE, LearningContentRepository
from app.repositories.source_repository import COMPLETED, FAILED, AttemptMismatchError
from app.schemas.learning import SubtopicContentRequest
from app.services.learning_content_service import LearningContentError, LearningContentService
from app.workers.document_indexing_worker import INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON


class ContentCallbackSender(Protocol):
    """처리 결과를 Spring에 알리는 전송기 규격 (실제 구현: SpringClient)"""

    async def send_result(
        self, stage: str, document_id: str, source_attempt_id: str, status: str, failure_code: str | None = None
    ) -> None: ...


class LearningContentWorker:
    """202 응답 뒤 생성·저장을 실행하고, 시도가 끝나면 결과를 Spring에 알린다. (AI-API-003, AI-API-006)

    처리 시도 1개를 자료의 모든 소주제가 함께 쓴다.
    그래서 소주제마다 알리지 않고, 시도 전체가 끝났을 때 한 번만 알린다.
    """

    def __init__(
        self,
        service: LearningContentService,
        results: LearningContentRepository,
        callback: ContentCallbackSender | None = None,
    ):
        self.service = service
        self.results = results
        # 서비스 토큰이 없는 로컬 환경에서는 None이다. 이때는 알림만 건너뛰고 저장은 그대로 한다.
        self.callback = callback

    async def run(self, request: SubtopicContentRequest, source_attempt_id: str) -> None:
        """BackgroundTasks가 부른다. 예외를 밖으로 내지 않는다."""
        try:
            finished = await self.service.create_content(request, source_attempt_id)
        except AttemptMismatchError:
            logger.warning("저장할 수 없는 시도라 결과를 버림 subtopicId=%s", request.subtopic_id)
        except LearningContentError as error:
            logger.warning("콘텐츠 생성 실패 subtopicId=%s code=%s", request.subtopic_id, error.business_code)
            await self._fail(request, source_attempt_id, error.business_code, error.reason)
        except Exception:
            logger.exception("예상하지 못한 콘텐츠 생성 오류 subtopicId=%s", request.subtopic_id)
            await self._fail(request, source_attempt_id, INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON)
        else:
            logger.info("콘텐츠 저장 subtopicId=%s 시도완료=%s", request.subtopic_id, finished)
            # finished는 마지막 소주제를 저장한 작업에서만 True다. 남은 소주제가 있으면 아직 알리지 않는다.
            if finished:
                await self._send(request, source_attempt_id, COMPLETED)

    async def _fail(self, request: SubtopicContentRequest, source_attempt_id: str, code: str, reason: str) -> None:
        try:
            await self.results.mark_failed(int(source_attempt_id), code, reason)
        except AttemptMismatchError:
            # 같은 자료의 다른 소주제가 먼저 실패를 기록한 경우다. 첫 실패 사유를 유지한다.
            # 실패를 먼저 기록한 작업이 이미 알리므로 여기서는 알리지 않는다.
            logger.warning("이미 끝난 시도라 실패를 기록하지 않음 subtopicId=%s", request.subtopic_id)
        except Exception:
            # 시도 행은 PROCESSING에 남는다. Spring 배치가 정리한다.
            # Spring은 DB에 저장된 결과를 읽으므로, 저장하지 못한 실패는 알려도 반영되지 않는다.
            logger.exception("실패 기록 실패 subtopicId=%s", request.subtopic_id)
        else:
            # 실패가 DB에 저장된 뒤에만 알린다.
            await self._send(request, source_attempt_id, FAILED, code)

    async def _send(
        self, request: SubtopicContentRequest, source_attempt_id: str, status: str, failure_code: str | None = None
    ) -> None:
        """시도 결과를 알린다. 실패해도 저장 결과는 그대로 두고 로그만 남긴다."""
        # 접수할 때 validate_request가 소주제의 실제 자료 번호 하나로 좁혀 두었으므로 첫 값이 그 자료다.
        document_id = request.document_ids[0]
        if self.callback is None:
            logger.info("콜백 미연결 documentId=%s status=%s", document_id, status)
            return
        try:
            await self.callback.send_result(CONTENT_STAGE, document_id, source_attempt_id, status, failure_code)
        except Exception:
            # 알림이 끝내 실패해도 Spring이 주기적으로 DB를 확인해 결과를 반영한다.
            logger.exception("콜백 전송 중단 documentId=%s", document_id)
