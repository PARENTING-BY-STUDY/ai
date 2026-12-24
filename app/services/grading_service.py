"""AI-API-007 · 주관식 답안 채점과 판정 결과 처리."""

from typing import Protocol

from httpx import TransportError
from openai import APIConnectionError, APIStatusError

from app.prompts.grading.generation import build_grading_prompt
from app.schemas.grading import SubjectiveGradingRequest, SubjectiveGradingResponse
from app.validators.grading_validator import parse_grading_output


class TextGenerator(Protocol):
    async def generate(self, prompt: str) -> str: ...


class GradingError(Exception):
    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    @classmethod
    def unavailable(cls):
        return cls(
            503,
            "AI_SERVICE_UNAVAILABLE",
            "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
        )

    @classmethod
    def unprocessable(cls):
        return cls(
            422,
            "AI_INPUT_UNPROCESSABLE",
            "AI가 처리할 수 없는 입력입니다.",
        )


class GradingService:
    def __init__(self, llm: TextGenerator):
        self.llm = llm

    async def grade(self, request: SubjectiveGradingRequest) -> SubjectiveGradingResponse:
        """정오와 근거를 반환하고, 판정 불가와 일시 장애를 구분한다."""
        prompt = build_grading_prompt(request)

        # 일시 장애에 대한 재시도는 Spring이 담당한다. (AI-API-007)
        try:
            raw = await self.llm.generate(prompt)
        except (TimeoutError, TransportError, APIConnectionError) as exc:
            raise GradingError.unavailable() from exc
        except APIStatusError as exc:
            if exc.status_code in (408, 429) or exc.status_code >= 500:
                raise GradingError.unavailable() from exc
            raise

        if not raw or not raw.strip():
            raise GradingError.unavailable()

        result = parse_grading_output(raw)
        if result.correct is None:
            raise GradingError.unprocessable()

        # 응답의 문항 ID는 Spring이 전달한 원래 값을 사용한다. (AI-API-007)
        return SubjectiveGradingResponse(
            question_id=request.question_id,
            correct=result.correct,
            reason=result.reason,
        )