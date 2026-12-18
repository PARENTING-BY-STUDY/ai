"""AI-API-002 · 개념 및 관계 추출

POST /internal/ai/v1/concept-extractions
- 접두어(/internal/ai/v1)는 app/main.py, 서비스 토큰 인증은 app/api/v1/router.py에서 붙는다.
- 오류는 명세 형식 { statusCode, businessCode, message }로 응답한다.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.schemas.concept import ConceptExtractionRequest, ConceptExtractionResponse, ErrorResponse
from app.services.concept_service import ConceptExtractionError, ConceptExtractionService

# 공통 코드(deps.py, exceptions.py)가 HTTPException(detail="코드")로 올리는 오류의 명세 메시지.
_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status_code: int, business_code: str, message: str) -> JSONResponse:
    body = ErrorResponse(status_code=status_code, business_code=business_code, message=message)
    return JSONResponse(status_code=status_code, content=body.model_dump())


class ConceptRoute(APIRoute):
    """이 라우터의 경로에만 명세 오류 형식을 적용한다.

    앱 전체 예외 처리기(main.py)를 바꾸면 다른 담당자의 API 응답까지 바뀌므로,
    공통 오류 형식이 팀에서 정해질 때까지 AI-API-002 경로 안에서만 변환한다.
    """

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI 기본값은 422지만 명세는 필수 값 누락·형식 오류를 400 INVALID_INPUT으로 정했다.
                # (422는 "AI가 처리할 수 없는 원문"에 쓴다.)
                return _error(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
            except ConceptExtractionError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise

        return wrapped


router = APIRouter(tags=["concept"], route_class=ConceptRoute)


def get_concept_service(request: Request) -> ConceptExtractionService:
    """요청마다 서비스를 조립한다.

    저장소는 app.state.chunk_repository / app.state.concept_graph_repository에서 꺼낸다.
    아직 DB 구현이 없어 lifespan에서 넣지 않으므로 실제 서버에서는 503이 난다.
    테스트는 app.dependency_overrides로 메모리 구현을 넣은 서비스로 바꿔 끼운다.
    """
    state = request.app.state
    llm = getattr(state, "llm_client", None)
    chunks = getattr(state, "chunk_repository", None)
    graphs = getattr(state, "concept_graph_repository", None)
    if llm is None or chunks is None or graphs is None:
        raise ConceptExtractionError.unavailable()
    return ConceptExtractionService(llm, chunks, graphs)


_ERROR_DOCS = {
    status: {"model": ErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (404, "DOCUMENT_NOT_FOUND"),
        (422, "AI_INPUT_UNPROCESSABLE"), (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}


@router.post(
    "/concept-extractions",
    response_model=ConceptExtractionResponse,
    responses=_ERROR_DOCS,
    summary="핵심 개념 및 관계 추출 (AI-API-002)",
)
async def extract_concepts(
    body: ConceptExtractionRequest,
    # Spring이 발급한 처리 시도 번호(DEC-AI-012). 같은 자료의 재시도를 구분하는 데 쓴다.
    source_attempt_id: Annotated[str, Header(alias="X-Source-Attempt-Id", max_length=64, pattern=r"\S")],
    service: Annotated[ConceptExtractionService, Depends(get_concept_service)],
) -> ConceptExtractionResponse:
    return await service.extract(body.document_id, source_attempt_id.strip())
