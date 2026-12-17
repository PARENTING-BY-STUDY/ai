import asyncio

from httpx import AsyncClient
from langchain_openai import ChatOpenAI

from app.core.config import Settings


class LlmClient:
    """공통 비동기 언어 모델 클라이언트. 모의 모드에서는 외부 요청을 보내지 않는다."""

    def __init__(self, settings: Settings, http: AsyncClient):
        self.delay = settings.fake_llm_delay_seconds
        self.model = None
        if not settings.fake_llm:
            self.model = ChatOpenAI(
                api_key=settings.openai_api_key,
                model=settings.openai_model,
                reasoning_effort=settings.openai_reasoning_effort,
                max_tokens=settings.openai_max_output_tokens,
                timeout=settings.openai_timeout_seconds,
                http_async_client=http,
            )

    async def generate(self, prompt: str) -> str:
        if self.model is None:
            await asyncio.sleep(self.delay)
            return "개발용 모의 응답입니다."
        result = await self.model.ainvoke(prompt)
        return result.text
