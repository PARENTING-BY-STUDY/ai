"""AI-API-005 · 챗봇 호출에서만 SDK 재시도를 차단하는지 검증한다."""

import asyncio

import pytest
from httpx import AsyncClient, MockTransport, Response
from openai import APIStatusError

from app.clients.chat_client import ChatEmbeddingClient, ChatLlmClient
from app.core.config import Settings


@pytest.mark.parametrize("client_type", ["llm", "embedding"])
def test_chat_model_503_has_no_sdk_retry(client_type):
    async def run():
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return Response(503, json={"error": {
                "message": "temporary failure", "type": "server_error", "code": "retry",
            }})

        settings = Settings(openai_api_key="test-key", fake_llm=False)
        async with AsyncClient(transport=MockTransport(respond)) as http:
            if client_type == "llm":
                client = ChatLlmClient(settings, http)
                with pytest.raises(APIStatusError):
                    await client.generate("테스트 질문")
            else:
                client = ChatEmbeddingClient(settings, http)
                with pytest.raises(APIStatusError):
                    await client.embed_query("테스트 질문")
        assert len(calls) == 1

    asyncio.run(run())


def test_fake_model_does_not_initialize_paid_clients():
    async def run():
        settings = Settings(openai_api_key="test-key", fake_llm=True, fake_llm_delay_seconds=0)
        async with AsyncClient(transport=MockTransport(lambda _: pytest.fail("실제 모델을 호출했다"))) as http:
            llm = ChatLlmClient(settings, http)
            assert await llm.generate("테스트 질문") == "개발용 모의 응답입니다."
            with pytest.raises(ValueError):
                ChatEmbeddingClient(settings, http)

    asyncio.run(run())
