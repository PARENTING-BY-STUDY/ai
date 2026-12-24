"""AI-API-007 · 주관식 AI 채점 요청 및 응답 모델."""

from typing import Annotated

from pydantic import StrictBool, StringConstraints

from app.schemas.base import CamelModel

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SubjectiveGradingRequest(CamelModel):
    # 실제 출제 당시의 문항 본문과 정답 인정 기준을 사용한다. (DEC-AI-014)
    question_id: NonBlank
    question: NonBlank
    answer: NonBlank
    reference_answer: NonBlank
    keywords: list[NonBlank]
    grading_criteria: NonBlank


class SubjectiveGradingResponse(CamelModel):
    question_id: NonBlank
    correct: StrictBool
    reason: NonBlank


class SubjectiveGradingErrorResponse(CamelModel):
    """AI-API-007 · 주관식 채점 오류 응답."""

    status_code: int
    business_code: NonBlank
    message: NonBlank