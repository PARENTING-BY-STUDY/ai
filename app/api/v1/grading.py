"""AI-API-007 · 주관식 채점."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_llm_client
from app.clients.grading_client import GradingLlmClient
from app.clients.llm_client import LlmClient
from app.core.exceptions import ServiceUnavailable
from app.core.logging import logger
from app.schemas.grading import (
    GradingFieldError,
    SubjectiveGradingErrorResponse,
    SubjectiveGradingRequest,
    SubjectiveGradingResponse,
    SubjectiveGradingValidationErrorResponse,
)
from app.services.grading_service import GradingError, GradingService

_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = SubjectiveGradingErrorResponse(
        status_code=status,
        business_code=code,
        message=message,
    )
    return JSONResponse(status_code=status, content=body.model_dump())


class GradingRoute(APIRoute):
    """주관식 채점 요청에서 발생한 오류를 내부 API 응답 형식으로 변환한다."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                # 입력 오류는 400으로 반환하고, 422는 실제 판정 불가에만 사용한다. (AI-API-007)
                fields = list(dict.fromkeys(
                    ".".join(str(part) for part in item["loc"] if part != "body") or "body"
                    for item in error.errors()
                ))
                body = SubjectiveGradingValidationErrorResponse(
                    status_code=400,
                    business_code="INVALID_INPUT",
                    message="입력값을 확인해 주세요.",
                    field_errors=[
                        GradingFieldError(field=field, reason="입력값을 확인해 주세요.")
                        for field in fields
                    ],
                )
                return JSONResponse(status_code=400, content=body.model_dump())
            except GradingError as error:
                # 채점 서비스가 구분한 판정 불가(422)와 일시 장애(503)를 유지한다. (AI-API-007)
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if isinstance(error.detail, str) and error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise
            except Exception as error:
                # 답안과 모델 응답 원문이 로그에 남지 않도록 예외 종류만 기록한다.
                logger.error("주관식 채점 처리 오류: %s", type(error).__name__)
                return _error(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

        return wrapped


router = APIRouter(tags=["grading"], route_class=GradingRoute)


def get_grading_service(
    request: Request,
    llm: Annotated[LlmClient, Depends(get_llm_client)],
) -> GradingService:
    """공통 HTTP 연결을 재사용하고, 실제 모델이 준비되지 않았으면 503을 발생시킨다."""
    settings = request.app.state.settings

    if settings.fake_llm:
        return GradingService(GradingLlmClient(settings, None))

    if llm.model is None:
        raise ServiceUnavailable()

    # 공통 HTTP 연결을 재사용하되 채점 전용 재시도 설정을 적용한다. (AI-API-007)
    client = GradingLlmClient(settings, llm.model.http_async_client)
    return GradingService(client)


_ERROR_DOCS = {
    status: {"model": SubjectiveGradingErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"),
        (401, "SERVICE_AUTH_FAILED"),
        (403, "ACCESS_DENIED"),
        (422, "AI_INPUT_UNPROCESSABLE"),
        (500, "INTERNAL_SERVER_ERROR"),
        (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}
# 입력 검증 오류에는 필드별 사유도 포함한다. (AI-API-007)
_ERROR_DOCS[400]["model"] = SubjectiveGradingValidationErrorResponse


@router.post(
    "/subjective-gradings",
    response_model=SubjectiveGradingResponse,
    responses=_ERROR_DOCS,
    summary="주관식 AI 채점 (AI-API-007)",
)
async def create_subjective_grading(
    body: SubjectiveGradingRequest,
    service: Annotated[GradingService, Depends(get_grading_service)],
) -> SubjectiveGradingResponse:
    """핵심어 대조만으로 정오가 불분명한 답안을 채점해 판정과 근거를 반환한다."""
    return await service.grade(body)
