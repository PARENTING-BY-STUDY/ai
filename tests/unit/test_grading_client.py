"""AI-API-007 · 주관식 채점 모의 응답과 재시도 설정 검증."""

import asyncio
from unittest.mock import patch

from httpx import AsyncClient

from app.clients.grading_client import GradingLlmClient
from app.core.config import Settings
from app.validators.grading_validator import parse_grading_output


def test_fake_grading_returns_valid_output_without_external_call():
    settings = Settings(fake_llm=True, fake_llm_delay_seconds=0)

    async def run():
        async with AsyncClient() as http:
            client = GradingLlmClient(settings, http)
            return await client.generate("테스트용 채점 요청")

    with patch("app.clients.grading_client.ChatOpenAI") as model:
        raw = asyncio.run(run())
        model.assert_not_called()

    result = parse_grading_output(raw)
    assert result.correct is False
    assert result.reason == "개발용 모의 채점 결과입니다."


def test_grading_disables_sdk_retries():
    settings = Settings(fake_llm=False, openai_api_key="test-key")

    async def run():
        async with AsyncClient() as http:
            with patch("app.clients.grading_client.ChatOpenAI") as model:
                GradingLlmClient(settings, http)

                model.assert_called_once()
                options = model.call_args.kwargs
                assert options["max_retries"] == 0
                assert options["http_async_client"] is http

    asyncio.run(run())
