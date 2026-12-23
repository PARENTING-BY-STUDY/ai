"""AI-API-005 · 챗봇에서만 OpenAI SDK 자동 재시도를 비활성화한다.

생성 및 임베딩 실행은 기존 공통 클라이언트의 메서드를 재사용한다.
공통 설정과 HTTP 연결은 그대로 사용하고 Spring이 일시 장애 재시도를 담당한다.
"""

from httpx import AsyncClient
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LlmClient
from app.core.config import Settings


class ChatLlmClient(LlmClient):
    def __init__(self, settings: Settings, http: AsyncClient):
        self.delay = settings.fake_llm_delay_seconds
        self.model = None if settings.fake_llm else ChatOpenAI(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            reasoning_effort=settings.openai_reasoning_effort,
            max_tokens=settings.openai_max_output_tokens,
            timeout=settings.openai_timeout_seconds,
            http_async_client=http,
            max_retries=0,
        )


class ChatEmbeddingClient(EmbeddingClient):
    def __init__(self, settings: Settings, http: AsyncClient):
        if settings.fake_llm:
            raise ValueError("모의 모드에서는 임베딩을 사용할 수 없습니다.")
        self.dimensions = settings.openai_embedding_dimensions
        self.model = OpenAIEmbeddings(
            api_key=settings.openai_api_key,
            model=settings.openai_embedding_model,
            dimensions=self.dimensions,
            timeout=settings.openai_timeout_seconds,
            http_async_client=http,
            check_embedding_ctx_length=False,
            max_retries=0,
        )
