import asyncio

import httpx
import pytest

from app.clients.embedding_client import EmbeddingClient
from app.clients.llm_client import LlmClient
from app.core.config import Settings
from app.schemas.base import CamelModel


def test_camel_model():
    class Document(CamelModel):
        document_id: int

    assert Document(document_id=7).model_dump() == {"documentId": 7}
    assert Document.model_validate({"documentId": 7}).document_id == 7


def test_fake_llm():
    async def run():
        settings = Settings(_env_file=None, fake_llm=True, fake_llm_delay_seconds=0)
        async with httpx.AsyncClient() as http:
            assert await LlmClient(settings, http).generate("테스트") == "개발용 모의 응답입니다."

    asyncio.run(run())


def test_clients_without_network():
    # HTTP 전송을 대체해 실제 키나 외부 요청 없이 응답 처리를 검증한다.
    def respond(request):
        if request.url.path.endswith("/embeddings"):
            return httpx.Response(200, json={
                "object": "list", "model": "test",
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1, 0.2]}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            })
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={
            "id": "test", "object": "chat.completion", "created": 1, "model": "test",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "성공"}}],
        })

    async def run():
        settings = Settings(_env_file=None, openai_api_key="test", fake_llm=False,
                            openai_embedding_dimensions=2)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            assert await LlmClient(settings, http).generate("테스트") == "성공"
            client = EmbeddingClient(settings, http)
            assert await client.embed_query("검색") == [0.1, 0.2]
            with pytest.raises(ValueError):
                await client.embed_documents(["하나", "둘"])

    asyncio.run(run())
