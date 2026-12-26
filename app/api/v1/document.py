"""AI-API-001 · 원문 분할 및 임베딩"""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.core.logging import logger
from app.loaders.file_storage import FileStorage
from app.repositories.source_repository import DbSourceRepository
from app.schemas.document import DocumentIndexingRequest, DocumentIndexingResponse
from app.services.document_indexing_service import DocumentIndexingError, DocumentIndexingService
from app.workers.document_indexing_worker import DocumentIndexingWorker


# 공통 코드(인증 등)가 올리는 오류 코드별 명세 메시지
_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status_code: int, business_code: str, message: str) -> JSONResponse:
    """명세 오류 형식으로 응답한다."""
    content = {"statusCode": status_code, "businessCode": business_code, "message": message}
    return JSONResponse(status_code=status_code, content=content)


class DocumentRoute(APIRoute):
    """이 경로의 오류만 명세 형식으로 바꾼다. 다른 API에는 영향 없음."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                # 입력 오류는 400. 로그에는 칸 이름만 남긴다(값 제외).
                fields = sorted({str(detail["loc"][-1]) for detail in error.errors()})
                logger.warning("입력 검증 실패 fields=%s", fields)
                return _error(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
            except DocumentIndexingError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise
            except Exception:
                logger.exception("예상하지 못한 접수 오류")
                return _error(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

        return wrapped


router = APIRouter(tags=["document"], route_class=DocumentRoute)


def get_document_indexing_worker(request: Request) -> DocumentIndexingWorker:
    """요청마다 worker를 조립한다. DB·임베딩·공유 폴더 중 하나라도 없으면 503."""
    state = request.app.state
    pool = state.postgres
    embedder = state.embedding_client
    storage_root = state.settings.source_storage_root
    # 빈 경로는 현재 폴더가 되므로 미설정으로 본다.
    if pool is None or embedder is None or not storage_root:
        raise DocumentIndexingError.unavailable()
    sources = DbSourceRepository(pool.connection)
    service = DocumentIndexingService(sources, FileStorage(Path(storage_root)), embedder)
    return DocumentIndexingWorker(service, sources, state.spring_client)


# Swagger 문서용 오류 목록
_ERROR_DOCS = {
    status: {"description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (404, "DOCUMENT_NOT_FOUND"),
        (422, "AI_INPUT_UNPROCESSABLE"), (500, "INTERNAL_SERVER_ERROR"), (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}


@router.post(
    "/document-indexing",
    status_code=202,
    response_model=DocumentIndexingResponse,
    responses=_ERROR_DOCS,
    summary="원문 분할 및 임베딩 접수",
)
async def index_document(
    body: DocumentIndexingRequest,
    # 처리 시도 번호. 숫자가 아니면 400.
    source_attempt_id: Annotated[str, Header(alias="X-Source-Attempt-Id", pattern=r"^\d{1,18}$")],
    worker: Annotated[DocumentIndexingWorker, Depends(get_document_indexing_worker)],
    background_tasks: BackgroundTasks,
) -> DocumentIndexingResponse:
    file_format = await worker.service.validate_request(body.document_id, body.file_ref, source_attempt_id)
    # 202 응답 후 실행
    background_tasks.add_task(worker.run, body.document_id, body.file_ref, source_attempt_id, file_format)
    return DocumentIndexingResponse(document_id=body.document_id)