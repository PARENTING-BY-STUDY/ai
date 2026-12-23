"""AI-API-005 · 챗봇 답변·근거 생성."""

from collections.abc import Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.deps import get_neo4j, get_postgres
from app.clients.chat_client import ChatEmbeddingClient, ChatLlmClient
from app.core.logging import logger
from app.repositories.chat_context_repository import DbChatContextRepository
from app.schemas.chat import (
    ChatErrorResponse, ChatFieldError, ChatRequest, ChatResponse, ChatValidationErrorResponse,
)
from app.services.chat_service import ChatError, ChatService

_COMMON_ERRORS = {
    "SERVICE_AUTH_FAILED": "서비스 인증에 실패했습니다.",
    "ACCESS_DENIED": "접근 권한이 없습니다.",
    "AI_SERVICE_UNAVAILABLE": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
}


def _error(status: int, code: str, message: str) -> JSONResponse:
    body = ChatErrorResponse(status_code=status, business_code=code, message=message)
    return JSONResponse(status_code=status, content=body.model_dump())


class ChatRoute(APIRoute):
    """다른 내부 API의 오류 형식을 변경하지 않고 챗봇 계약을 적용한다."""

    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                fields = list(dict.fromkeys(
                    ".".join(str(part) for part in item["loc"] if part != "body") or "body"
                    for item in error.errors()
                ))
                body = ChatValidationErrorResponse(
                    status_code=400, business_code="INVALID_INPUT", message="입력값을 확인해 주세요.",
                    field_errors=[ChatFieldError(field=field, reason="입력값을 확인해 주세요.") for field in fields],
                )
                return JSONResponse(status_code=400, content=body.model_dump())
            except ChatError as error:
                return _error(error.status_code, error.business_code, error.message)
            except HTTPException as error:
                if isinstance(error.detail, str) and error.detail in _COMMON_ERRORS:
                    return _error(error.status_code, error.detail, _COMMON_ERRORS[error.detail])
                raise
            except Exception as error:
                logger.error("챗봇 처리 오류: %s", type(error).__name__)
                return _error(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

        return wrapped


router = APIRouter(tags=["chat"], route_class=ChatRoute)


def get_chat_service(request: Request) -> ChatService:
    state = request.app.state
    repository = getattr(state, "chat_context_repository", None)
    if repository is None and state.postgres is not None and state.neo4j is not None:
        repository = DbChatContextRepository(
            partial(asynccontextmanager(get_postgres), request),
            partial(asynccontextmanager(get_neo4j), request),
        )
    settings = state.settings
    llm = state.llm_client
    embedder = state.embedding_client
    # 공통 HTTP 연결을 사용하되, 챗봇 요청에서만 SDK 재시도를 차단한다. (DEC-AI-009)
    if llm is not None and llm.model is not None:
        llm = ChatLlmClient(settings, llm.model.http_async_client)
    if embedder is not None:
        embedder = ChatEmbeddingClient(settings, embedder.model.http_async_client)
    return ChatService(llm, embedder, repository, fake_llm=settings.fake_llm)


_ERROR_DOCS = {
    status: {"model": ChatErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (403, "ACCESS_DENIED"),
        (422, "AI_INPUT_UNPROCESSABLE"), (500, "INTERNAL_SERVER_ERROR"),
        (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}
_ERROR_DOCS[400]["model"] = ChatValidationErrorResponse


@router.post(
    "/chat-responses", response_model=ChatResponse, responses=_ERROR_DOCS,
    summary="챗봇 답변·근거 생성 (AI-API-005)",
)
async def create_chat_response(
    body: ChatRequest,
    service: Annotated[ChatService, Depends(get_chat_service)],
) -> ChatResponse:
    return await service.respond(body)
