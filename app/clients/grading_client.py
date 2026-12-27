"""AI-API-007 · 주관식 채점용 언어 모델 클라이언트."""

import asyncio

from httpx import AsyncClient
from langchain_openai import ChatOpenAI

from app.clients.llm_client import LlmClient
from app.core.config import Settings


class GradingLlmClient(LlmClient):
    def __init__(self, settings: Settings, http: AsyncClient | None):
        self.delay = settings.fake_llm_delay_seconds
        self.model = None

        if not settings.fake_llm:
            # 모의 모드에서만 HTTP 연결 없이 채점할 수 있다. (AI-API-007)
            if http is None:
                raise ValueError("실제 채점에는 HTTP 클라이언트가 필요합니다.")

            self.model = ChatOpenAI(
                api_key=settings.openai_api_key,
                model=settings.openai_model,
                reasoning_effort=settings.openai_reasoning_effort,
                max_tokens=settings.openai_max_output_tokens,
                timeout=settings.openai_timeout_seconds,
                http_async_client=http,
                # 일시 장애 재시도는 Spring이 담당하므로 SDK 자동 재시도를 끈다. (AI-API-007)
                max_retries=0,
            )

    async def generate(self, prompt: str) -> str:
        if self.model is None:
            await asyncio.sleep(self.delay)
            return '{"correct": false, "reason": "개발용 모의 채점 결과입니다."}'

        return await super().generate(prompt)
