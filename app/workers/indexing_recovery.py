"""서버 재시작 시 중단된 색인 정리 및 콜백 (AI-API-006)"""

from app.core.logging import logger
from app.repositories.source_repository import FAILED, SourceRepository
from app.workers.document_indexing_worker import DocumentCallbackSender

# 서버 중단 시 실패 코드와 사유 (Spring 자동 재시도 대상)
INTERRUPTED_CODE = "AI_SERVICE_UNAVAILABLE"
INTERRUPTED_REASON = "AI 서버가 다시 시작되어 처리가 중단되었습니다."


async def fail_interrupted(sources: SourceRepository) -> list[tuple[int, int]]:
    """중단된 색인을 실패로 저장 후 (자료 번호, 작업 번호) 목록 반환 (서버 시작 시에만 호출)"""
    # AI 서버 한 대 실행 기준 (여러 대일 시 다른 서버의 정상 작업도 실패로 저장됨)
    try:
        interrupted = await sources.fail_all_processing(INTERRUPTED_CODE, INTERRUPTED_REASON)
    except Exception:
        # 저장 실패 시에도 AI 서버는 시작 (중단된 색인은 Spring이 실패 처리 후 재시도)
        logger.exception("중단된 색인 정리 실패")
        return []
    if interrupted:
        logger.warning("중단된 색인 정리 완료 count=%d", len(interrupted))
    return interrupted


async def notify_interrupted(interrupted: list[tuple[int, int]], callback: DocumentCallbackSender | None) -> None:
    """중단된 색인의 실패 결과를 Spring에 콜백 (전송 실패 시 Spring이 DB에서 결과 확인)"""
    # AI_SERVICE_TOKEN이 없을 시 콜백 생략
    if callback is None:
        return
    for source_id, source_attempt_id in interrupted:
        try:
            await callback.send_indexing_result(str(source_id), str(source_attempt_id), FAILED, INTERRUPTED_CODE)
        except Exception:
            # 한 건의 전송 실패 시에도 나머지 콜백은 계속 전송
            logger.exception("콜백 전송 중단 documentId=%s", source_id)