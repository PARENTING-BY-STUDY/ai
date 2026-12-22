"""AI-API-003 · 소주제 학습 콘텐츠 생성 백그라운드 실행"""

from app.core.logging import logger
from app.repositories.learning_content_repository import LearningContentRepository
from app.repositories.source_repository import AttemptMismatchError
from app.schemas.learning import SubtopicContentRequest
from app.services.learning_content_service import LearningContentError, LearningContentService
from app.workers.document_indexing_worker import INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON


class LearningContentWorker:
    """202 응답 뒤 생성·저장을 실행하고, 실패하면 처리 시도에 기록한다."""

    def __init__(self, service: LearningContentService, results: LearningContentRepository):
        self.service = service
        self.results = results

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
            # TODO(AI-API-006): 콜백 전송을 만든 뒤, 시도가 끝난 경우(완료 또는 실패 기록 성공)에만 한 번 보낸다.
            logger.info("콘텐츠 저장 subtopicId=%s 시도완료=%s", request.subtopic_id, finished)

    async def _fail(self, request: SubtopicContentRequest, source_attempt_id: str, code: str, reason: str) -> None:
        try:
            await self.results.mark_failed(int(source_attempt_id), code, reason)
        except AttemptMismatchError:
            # 같은 자료의 다른 소주제가 먼저 실패를 기록한 경우다. 첫 실패 사유를 유지한다.
            logger.warning("이미 끝난 시도라 실패를 기록하지 않음 subtopicId=%s", request.subtopic_id)
        except Exception:
            # 시도 행은 PROCESSING에 남는다. Spring 배치가 정리한다.
            logger.exception("실패 기록 실패 subtopicId=%s", request.subtopic_id)
