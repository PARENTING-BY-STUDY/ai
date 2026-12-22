"""AI-API-004 · 수확제 콘텐츠 생성

POST /internal/ai/v1/festival-content-generations
- 공통 접두어(/internal/ai/v1)는 app/main.py, 서비스 토큰 인증은 app/api/v1/router.py에서 적용한다.
- 오류는 명세 형식 { statusCode, businessCode, message }로 응답한다.
"""

from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_neo4j, get_postgres
from app.core.logging import logger
from app.repositories.festival_context_repository import DbFestivalContextRepository
from app.schemas.festival import (
    ErrorResponse,
    FestivalContentRequest,
    FestivalContentResponse,
)
from app.services.festival_content_service import (
    FestivalContentError,
    FestivalContentService,
)

_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status_code: int, business_code: str, message: str) -> JSONResponse:
    body = ErrorResponse(status_code=status_code, business_code=business_code, message=message)
    return JSONResponse(status_code=status_code, content=body.model_dump())


class FestivalRoute(APIRoute):
    """수확제 라우터 내부에서만 명세 오류 형식을 적용해 다른 담당자 경로에 영향을 주지 않는다."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return _error(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
            except FestivalContentError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise
            except Exception:
                logger.exception("수확제 콘텐츠 생성 중 예상하지 못한 서버 오류")
                return _error(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

        return wrapped


router = APIRouter(tags=["festival"], route_class=FestivalRoute)


def get_festival_service(request: Request) -> FestivalContentService:
    """요청별 저장소를 구성하며 DB 연결은 근거 조회 중에만 빌린다."""
    state = request.app.state
    llm = getattr(state, "llm_client", None)
    contexts = getattr(state, "festival_context_repository", None)
    if llm is None:
        raise FestivalContentError.unavailable()
    if contexts is None:
        if getattr(state, "postgres", None) is None or getattr(state, "neo4j", None) is None:
            raise FestivalContentError.unavailable()
        contexts = DbFestivalContextRepository(
            partial(asynccontextmanager(get_postgres), request),
            partial(asynccontextmanager(get_neo4j), request),
        )
    return FestivalContentService(llm, contexts)


_ERROR_DOCS = {
    status: {"model": ErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"),
        (401, "SERVICE_AUTH_FAILED"),
        (403, "ACCESS_DENIED"),
        (422, "AI_INPUT_UNPROCESSABLE"),
        (500, "INTERNAL_SERVER_ERROR"),
        (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}


@router.post(
    "/festival-content-generations",
    response_model=FestivalContentResponse,
    responses=_ERROR_DOCS,
    summary="수확제 콘텐츠 생성 (AI-API-004)",
)
async def generate_festival_content(
    body: FestivalContentRequest,
    service: Annotated[FestivalContentService, Depends(get_festival_service)],
) -> FestivalContentResponse:
    return await service.generate(body)
