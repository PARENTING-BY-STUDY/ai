"""AI-API-003 · 소주제 학습 콘텐츠 생성

POST /internal/ai/v1/subtopic-content-generations
- 접두어(/internal/ai/v1)는 app/main.py, 서비스 토큰 인증은 app/api/v1/router.py에서 붙는다.
- 오류는 명세 형식 { statusCode, businessCode, message }로 응답한다.
"""

from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_neo4j, get_postgres
from app.repositories.learning_context_repository import DbLearningContextRepository
from app.schemas.learning import (
    ErrorResponse,
    SubtopicContentRequest,
    SubtopicContentResponse,
)
from app.services.learning_content_service import (
    LearningContentError,
    LearningContentService,
)

# 공통 코드(deps.py, exceptions.py)가 HTTPException(detail="코드")로 올리는 오류의 명세 메시지.
_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status_code: int, business_code: str, message: str) -> JSONResponse:
    body = ErrorResponse(status_code=status_code, business_code=business_code, message=message)
    return JSONResponse(status_code=status_code, content=body.model_dump())


class LearningRoute(APIRoute):
    """이 라우터의 경로에만 명세 오류 형식을 적용한다.

    앱 전체 예외 처리기(main.py)를 바꾸면 다른 담당자의 API 응답까지 바뀌므로,
    공통 오류 형식이 팀에서 정해질 때까지 이 경로 안에서만 변환한다(AI-API-002와 같은 방식).
    """

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI 기본값은 422지만 명세는 필수 값 누락·형식 오류를 400 INVALID_INPUT으로 정했다.
                # (422는 "문항을 만들 근거 부족"에 쓴다.)
                return _error(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
            except LearningContentError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise

        return wrapped


router = APIRouter(tags=["learning"], route_class=LearningRoute)


def get_learning_service(request: Request) -> LearningContentService:
    """요청별 저장소를 구성하고, DB 연결은 원문·개념 조회 중에만 빌린다."""
    state = request.app.state
    llm = getattr(state, "llm_client", None)
    contexts = getattr(state, "learning_context_repository", None)
    if llm is None:
        raise LearningContentError.unavailable()
    if contexts is None:
        if state.postgres is None or state.neo4j is None:
            raise LearningContentError.unavailable()
        # 공통 의존성의 정리 코드를 조회 직후 실행해 모델 응답 대기 중에는 연결을 점유하지 않는다.
        contexts = DbLearningContextRepository(
            partial(asynccontextmanager(get_postgres), request),
            partial(asynccontextmanager(get_neo4j), request),
        )
    return LearningContentService(llm, contexts)


_ERROR_DOCS = {
    status: {"model": ErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (403, "ACCESS_DENIED"),
        (422, "AI_INPUT_UNPROCESSABLE"), (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}


@router.post(
    "/subtopic-content-generations",
    response_model=SubtopicContentResponse,
    responses=_ERROR_DOCS,
    summary="소주제 학습 콘텐츠 생성 (AI-API-003)",
)
async def generate_subtopic_content(
    body: SubtopicContentRequest,
    # Spring이 발급한 처리 시도 번호(DEC-AI-012). 같은 자료의 재시도를 구분하는 데 쓴다.
    source_attempt_id: Annotated[str, Header(alias="X-Source-Attempt-Id", max_length=64, pattern=r"\S")],
    service: Annotated[LearningContentService, Depends(get_learning_service)],
) -> SubtopicContentResponse:
    return await service.generate(body, source_attempt_id.strip())
