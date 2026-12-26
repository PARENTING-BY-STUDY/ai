from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from httpx import AsyncClient

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LlmClient
from app.clients.spring_client import SpringClient
from app.core.config import Settings
from app.core.logging import logger
from app.db.neo4j import create_driver
from app.db.postgres import create_pool

# Spring 콜백 응답 제한 시간 (단위: 초)
SPRING_TIMEOUT_SECONDS = 10


@asynccontextmanager
async def lifespan(app: FastAPI):
    """서버에서 공유할 자원을 준비하고 시작 실패나 종료 시 역순으로 정리한다."""
    settings = Settings()
    app.state.settings = settings
    app.state.postgres = app.state.neo4j = None
    app.state.llm_client = app.state.embedding_client = None
    app.state.spring_client = None
    async with AsyncExitStack() as stack:
        url = settings.database_url.get_secret_value()
        if url:
            pool = create_pool(url)
            stack.push_async_callback(pool.close)
            await pool.open(wait=True, timeout=10)
            app.state.postgres = pool
        if settings.neo4j_uri:
            driver = create_driver(
                settings.neo4j_uri, settings.neo4j_username,
                settings.neo4j_password.get_secret_value(),
            )
            stack.push_async_callback(driver.close)
            await driver.verify_connectivity()
            app.state.neo4j = driver

        # 모의 모드에서는 키가 있어도 유료 임베딩 호출을 허용하지 않는다.
        if settings.fake_llm or settings.openai_api_key.get_secret_value():
            http = await stack.enter_async_context(AsyncClient(timeout=settings.openai_timeout_seconds))
            app.state.llm_client = LlmClient(settings, http)
            if not settings.fake_llm:
                app.state.embedding_client = EmbeddingClient(settings, http)

        # Spring 콜백 연결 (AI_SERVICE_TOKEN이 없을 시 생략)
        if settings.ai_service_token.get_secret_value():
            spring_http = await stack.enter_async_context(AsyncClient(timeout=SPRING_TIMEOUT_SECONDS))
            app.state.spring_client = SpringClient(settings, spring_http)

        logger.info("PostgreSQL=%s Neo4j=%s", bool(url), bool(settings.neo4j_uri))
        yield