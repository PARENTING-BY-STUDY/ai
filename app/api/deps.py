from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LlmClient
from app.core.exceptions import ServiceUnavailable
from app.core.security import valid_token


def require_service_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
):
    # 내부 API는 Spring과 공유하는 서비스 토큰으로 인증한다.
    expected = request.app.state.settings.ai_service_token.get_secret_value()
    if not expected:
        raise ServiceUnavailable()
    if not valid_token(credentials.credentials if credentials else None, expected):
        raise HTTPException(status_code=401, detail="SERVICE_AUTH_FAILED")


async def get_postgres(request: Request):
    pool = request.app.state.postgres
    if pool is None:
        raise ServiceUnavailable()
    async with pool.connection() as connection:
        yield connection


async def get_neo4j(request: Request):
    driver = request.app.state.neo4j
    if driver is None:
        raise ServiceUnavailable()
    async with driver.session(database=request.app.state.settings.neo4j_database) as session:
        yield session

# 설정되지 않은 클라이언트는 실제 요청이 들어왔을 때 503으로 안내한다.
def get_llm_client(request: Request) -> LlmClient:
    client = request.app.state.llm_client
    if client is None:
        raise ServiceUnavailable()
    return client


def get_embedding_client(request: Request) -> EmbeddingClient:
    client = request.app.state.embedding_client
    if client is None:
        raise ServiceUnavailable()
    return client
