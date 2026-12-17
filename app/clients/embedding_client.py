from httpx import AsyncClient
from langchain_openai import OpenAIEmbeddings

from app.core.config import Settings


class EmbeddingClient:
    """학습 자료와 검색 질문에 같은 모델과 벡터 차원을 적용한다."""

    def __init__(self, settings: Settings, http: AsyncClient):
        self.dimensions = settings.openai_embedding_dimensions
        self.model = OpenAIEmbeddings(
            api_key=settings.openai_api_key,
            model=settings.openai_embedding_model,
            dimensions=self.dimensions,
            timeout=settings.openai_timeout_seconds,
            http_async_client=http,
            # 청크 분할은 app/chunking에서 수행한다.
            check_embedding_ctx_length=False,
        )

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = await self.model.aembed_documents(texts)
        if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
            raise ValueError("임베딩 개수 또는 벡터 차원이 설정과 다릅니다.")
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]
