"""개념 그래프 조회 및 삭제"""

from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_neo4j
from app.core.logging import logger
from app.repositories.concept_graph_delete_repository import Neo4jConceptGraphDeleteRepository
from app.repositories.concept_graph_query_repository import Neo4jConceptGraphQueryRepository
from app.schemas.concept_graph import ConceptGraphResponse
from app.services.concept_graph_delete_service import ConceptGraphDeleteService
from app.services.concept_graph_service import ConceptGraphError, ConceptGraphService

# 공통 코드(인증·DB 연결)의 오류별 명세 메시지
_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}

def _error(status_code: int, business_code: str, message: str) -> JSONResponse:
    content = {"statusCode": status_code, "businessCode": business_code, "message": message}
    return JSONResponse(status_code=status_code, content=content)

class ConceptGraphRoute(APIRoute):
    """이 API의 오류를 명세 형식으로 변환"""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return _error(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
            except ConceptGraphError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise
            except Exception:
                logger.exception("개념 그래프 처리 중 예상하지 못한 오류")
                return _error(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

        return wrapped


router = APIRouter(tags=["concept-graph"], route_class=ConceptGraphRoute)


def get_concept_graph_service(request: Request) -> ConceptGraphService:
    # 조회 시점에만 Neo4j 세션 사용
    session = partial(asynccontextmanager(get_neo4j), request)
    return ConceptGraphService(Neo4jConceptGraphQueryRepository(session))


def get_concept_graph_delete_service(request: Request) -> ConceptGraphDeleteService:
    # 삭제 시점에만 Neo4j 세션 사용
    session = partial(asynccontextmanager(get_neo4j), request)
    return ConceptGraphDeleteService(Neo4jConceptGraphDeleteRepository(session))


# Swagger 오류 목록
_ERROR_DOCS = {
    status: {"description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (404, "DOCUMENT_NOT_FOUND"),
        (500, "INTERNAL_SERVER_ERROR"), (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}

@router.get(
    "/documents/{documentId}/concept-graph",
    response_model=ConceptGraphResponse,
    responses=_ERROR_DOCS,
    summary="개념 분석 결과 조회 (AI-API-009)",
)

async def get_concept_graph(
    # 숫자 1~18자리
    document_id: Annotated[str, Path(alias="documentId", pattern=r"^[0-9]{1,18}$")],
    service: Annotated[ConceptGraphService, Depends(get_concept_graph_service)],
) -> ConceptGraphResponse:
    return await service.get_graph(document_id)


@router.delete(
    "/documents/{documentId}/concept-graph",
    status_code=204,
    responses={status: doc for status, doc in _ERROR_DOCS.items() if status != 404},
    summary="개념 그래프 삭제 (DOC-API-002)",
)
async def delete_concept_graph(
    # 숫자 1~18자리
    document_id: Annotated[str, Path(alias="documentId", pattern=r"^[0-9]{1,18}$")],
    service: Annotated[ConceptGraphDeleteService, Depends(get_concept_graph_delete_service)],
) -> None:
    # 이미 없는 자료도 204 (재요청 시 동일한 결과)
    await service.delete_graph(document_id)