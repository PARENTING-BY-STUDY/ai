"""AI-API-007 · 모의 언어 모델을 사용한 주관식 채점 서비스 검증."""

import asyncio
import json
from unittest.mock import Mock

import httpx
import pytest
from openai import APIConnectionError, APIStatusError

from app.prompts.grading.generation import build_grading_prompt
from app.schemas.grading import SubjectiveGradingRequest
from app.services.grading_service import GradingError, GradingService, TextGenerator


@pytest.fixture
def grading_request():
    return SubjectiveGradingRequest(
        question_id="q-1",
        question="예외 조건이 있으면 일반 규칙은 어떻게 적용되는가?",
        answer="예외가 있으면 일반 규칙을 적용하지 않는다.",
        reference_answer="예외 조건을 충족하면 일반 규칙을 적용하지 않는다.",
        keywords=["예외 조건", "적용 제외"],
        grading_criteria="예외 조건에 따른 일반 규칙의 적용 제외를 설명하면 정답이다.",
    )


@pytest.fixture
def llm():
    return Mock(spec=TextGenerator)


def make_status_error(status_code: int) -> APIStatusError:
    """외부 요청 없이 모델 제공자의 HTTP 오류를 재현한다."""
    request = httpx.Request("POST", "https://example.invalid/grading")
    response = httpx.Response(status_code, request=request)
    return APIStatusError("모의 HTTP 오류", response=response, body=None)


@pytest.mark.parametrize("correct", [True, False], ids=["correct", "incorrect"])
def test_grade_returns_original_question_id_and_result(grading_request, llm, correct):
    reason = "정답 인정 기준을 충족했다." if correct else "정답 인정 기준을 충족하지 못했다."
    llm.generate.return_value = json.dumps({"correct": correct, "reason": reason})

    result = asyncio.run(GradingService(llm).grade(grading_request))

    assert result.question_id == grading_request.question_id
    assert result.correct is correct
    assert result.reason == reason
    llm.generate.assert_awaited_once_with(build_grading_prompt(grading_request))


def test_grade_returns_422_for_ungradable_answer(grading_request, llm):
    llm.generate.return_value = '{"correct": null, "reason": "판정 근거가 부족하다."}'

    with pytest.raises(GradingError) as exc_info:
        asyncio.run(GradingService(llm).grade(grading_request))

    assert exc_info.value.status_code == 422
    assert exc_info.value.business_code == "AI_INPUT_UNPROCESSABLE"
    llm.generate.assert_awaited_once()


@pytest.mark.parametrize("raw", ["", " \n\t "], ids=["empty", "whitespace"])
def test_grade_returns_503_for_empty_response(grading_request, llm, raw):
    llm.generate.return_value = raw

    with pytest.raises(GradingError) as exc_info:
        asyncio.run(GradingService(llm).grade(grading_request))

    assert exc_info.value.status_code == 503
    assert exc_info.value.business_code == "AI_SERVICE_UNAVAILABLE"
    llm.generate.assert_awaited_once()


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError(),
        httpx.ConnectError("모의 연결 실패"),
        APIConnectionError(request=httpx.Request("POST", "https://example.invalid/grading")),
        make_status_error(408),
        make_status_error(429),
        make_status_error(500),
    ],
    ids=["timeout", "httpx-connection", "sdk-connection", "http-408", "http-429", "http-500"],
)
def test_grade_returns_503_without_service_retry(grading_request, llm, error):
    llm.generate.side_effect = error

    with pytest.raises(GradingError) as exc_info:
        asyncio.run(GradingService(llm).grade(grading_request))

    assert exc_info.value.status_code == 503
    assert exc_info.value.business_code == "AI_SERVICE_UNAVAILABLE"
    assert exc_info.value.__cause__ is error
    llm.generate.assert_awaited_once()


def test_grade_propagates_provider_auth_error(grading_request, llm):
    error = make_status_error(401)
    llm.generate.side_effect = error

    with pytest.raises(APIStatusError) as exc_info:
        asyncio.run(GradingService(llm).grade(grading_request))

    assert exc_info.value is error
    llm.generate.assert_awaited_once()


@pytest.mark.parametrize(
    "raw",
    ['{"correct": true,', '{"reason": "판정 근거"}'],
    ids=["broken-json", "missing-correct"],
)
def test_grade_propagates_invalid_model_output(grading_request, llm, raw):
    llm.generate.return_value = raw

    with pytest.raises(ValueError, match="채점 모델 응답 형식이 올바르지 않습니다"):
        asyncio.run(GradingService(llm).grade(grading_request))

    llm.generate.assert_awaited_once()