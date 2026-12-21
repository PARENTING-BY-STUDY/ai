"""AI-API-002 · 개념 및 관계 추출

POST /internal/ai/v1/concept-extractions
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
from app.repositories.chunk_repository import PostgresChunkRepository
from app.repositories.concept_graph_repository import Neo4jConceptGraphRepository
from app.schemas.concept import (
    ConceptExtractionRequest,
    ConceptExtractionResponse,
    ErrorResponse,
)
from app.services.concept_service import (
    ConceptExtractionError,
    ConceptExtractionService,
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
    """모델 응답을 기다리는 동안 DB 연결을 점유하지 않도록 조회·저장 시점에만 연결을 빌린다."""
    # FastAPI가 아래의 Depends(get_concept_service)를 만나면 요청마다 이 함수를 호출한다.
    # 여기서는 필요한 객체만 준비한다. 실제 조회 → 개념 추출 → 검증 → 저장 순서는
    # app/services/concept_service.py의 ConceptExtractionService.extract에서 확인할 수 있다.
    state = request.app.state
    # app.state는 서버 시작 시 준비한 자원을 여러 요청이 공유하는 곳이다.
    # getattr의 마지막 인수 None은 해당 이름이 등록되지 않았을 때 사용할 기본값이다.
    llm = getattr(state, "llm_client", None)
    chunks = getattr(state, "chunk_repository", None)
    graphs = getattr(state, "concept_graph_repository", None)
    # 모델이나 DB가 준비되지 않은 경우는 503이다. 자료를 조회했지만 찾지 못한 404와 구분한다.
    if llm is None:
        raise ConceptExtractionError.unavailable()
    # 미리 넣어 둔 저장소가 있으면 그대로 쓴다. 없을 때만 실제 DB용 저장소를 만든다.
    if chunks is None:
        if getattr(state, "postgres", None) is None:
            raise ConceptExtractionError.unavailable()
        # get_postgres는 yield로 연결을 빌려준다. asynccontextmanager로 감싸면
        # 저장소가 async with를 벗어날 때 예외가 발생한 경우에도 연결을 풀에 돌려준다.
        # partial은 request를 미리 채워 저장소가 인수 없이 호출할 수 있는 함수를 만든다.
        chunks = PostgresChunkRepository(partial(asynccontextmanager(get_postgres), request))
    if graphs is None:
        if getattr(state, "neo4j", None) is None:
            raise ConceptExtractionError.unavailable()
        # Neo4j도 같은 방식으로 저장 직전에만 세션을 연다. 이 시점에는 아직 쿼리를 실행하지 않는다.
        graphs = Neo4jConceptGraphRepository(partial(asynccontextmanager(get_neo4j), request))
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
    # document_id는 자료 자체의 번호이고 source_attempt_id는 이번 처리 시도의 번호다.
    # 같은 자료를 재처리해도 자료 번호는 유지되므로 기존 그래프를 찾아 교체할 수 있다.
    return await service.extract(body.document_id, source_attempt_id.strip())
