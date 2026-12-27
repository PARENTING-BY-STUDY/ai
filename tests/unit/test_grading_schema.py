"""AI-API-007 · 주관식 AI 채점 요청 및 응답 형식 검증."""

import pytest
from pydantic import ValidationError

from app.schemas.grading import (
    SubjectiveGradingErrorResponse,
    SubjectiveGradingRequest,
    SubjectiveGradingResponse,
)


@pytest.fixture
def grading_payload():
    return {
        "questionId": "q-1",
        "question": "예외 조건이 존재하면 일반 규칙은 어떻게 적용되는가?",
        "answer": "예외 조건이 있으면 일반 규칙이 적용되지 않는다.",
        "referenceAnswer": "예외 조건을 충족하면 일반 규칙이 적용되지 않는다.",
        "keywords": ["예외 조건", "적용되지 않는다"],
        "gradingCriteria": "예외 조건에 따른 일반 규칙의 적용 제외를 설명하면 정답으로 인정한다.",
    }


def test_grading_request_preserves_camel_case(grading_payload):
    request = SubjectiveGradingRequest.model_validate(grading_payload)

    assert request.model_dump() == grading_payload


@pytest.mark.parametrize(
    "field",
    ["questionId", "question", "answer", "referenceAnswer", "keywords", "gradingCriteria"],
)
def test_grading_request_rejects_missing_field(grading_payload, field):
    del grading_payload[field]

    with pytest.raises(ValidationError) as exc_info:
        SubjectiveGradingRequest.model_validate(grading_payload)

    assert exc_info.value.errors()[0]["loc"] == (field,)


def test_grading_request_rejects_blank_answer(grading_payload):
    grading_payload["answer"] = "   "

    with pytest.raises(ValidationError) as exc_info:
        SubjectiveGradingRequest.model_validate(grading_payload)

    assert exc_info.value.errors()[0]["loc"] == ("answer",)


def test_grading_response_uses_camel_case():
    response = SubjectiveGradingResponse(
        question_id="q-1",
        correct=True,
        reason="예외 조건에 따른 적용 제외를 설명함",
    )

    assert response.model_dump() == {
        "questionId": "q-1",
        "correct": True,
        "reason": "예외 조건에 따른 적용 제외를 설명함",
    }


@pytest.mark.parametrize("correct", ["true", 1, None])
def test_grading_response_rejects_non_boolean(correct):
    with pytest.raises(ValidationError):
        SubjectiveGradingResponse(
            question_id="q-1",
            correct=correct,
            reason="채점 근거",
        )


def test_grading_error_response_uses_camel_case():
    response = SubjectiveGradingErrorResponse(
        status_code=503,
        business_code="AI_SERVICE_UNAVAILABLE",
        message="AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
    )

    assert response.model_dump() == {
        "statusCode": 503,
        "businessCode": "AI_SERVICE_UNAVAILABLE",
        "message": "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
    }