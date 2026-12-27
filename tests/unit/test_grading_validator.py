"""AI-API-007 · 주관식 채점 모델의 출력 검증."""

import json

import pytest

from app.validators.grading_validator import parse_grading_output


@pytest.mark.parametrize(
    ("correct", "reason"),
    [
        (True, "예외 조건에 따른 적용 제외를 설명했다."),
        (False, "일반 규칙이 항상 적용된다고 답했다."),
        (None, "제시된 채점 기준만으로 정오를 결정할 수 없다."),
    ],
    ids=["correct", "incorrect", "ungradable"],
)
def test_parse_grading_output_accepts_valid_result(correct, reason):
    raw = json.dumps({"correct": correct, "reason": f"  {reason}  "})

    result = parse_grading_output(raw)

    assert result.correct is correct
    assert result.reason == reason


@pytest.mark.parametrize("raw", ["", " \n\t "])
def test_parse_grading_output_rejects_empty_response(raw):
    with pytest.raises(ValueError, match="채점 모델 응답이 비어 있습니다"):
        parse_grading_output(raw)


@pytest.mark.parametrize(
    "raw",
    [
        '{"correct": true,',
        '{"reason": "판정 근거"}',
        '{"correct": true}',
        '{"correct": "true", "reason": "판정 근거"}',
        '{"correct": 1, "reason": "판정 근거"}',
        '{"correct": false, "reason": "   "}',
        '{"correct": null, "reason": null}',
        '{"correct": true, "reason": "판정 근거", "questionId": "q-2"}',
        '```json\n{"correct": true, "reason": "판정 근거"}\n```',
    ],
    ids=[
        "broken-json",
        "missing-correct",
        "missing-reason",
        "string-boolean",
        "numeric-boolean",
        "blank-reason",
        "null-reason",
        "extra-question-id",
        "markdown-code-block",
    ],
)
def test_parse_grading_output_rejects_invalid_format(raw):
    with pytest.raises(ValueError, match="채점 모델 응답 형식이 올바르지 않습니다"):
        parse_grading_output(raw)