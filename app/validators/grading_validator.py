"""AI-API-007 · 주관식 채점 모델의 출력 형식을 검증한다."""

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from app.schemas.grading import NonBlank


class ModelGradingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 명시적인 null만 판정 불가로 인정한다. (AI-API-007)
    correct: StrictBool | None
    reason: NonBlank


def parse_grading_output(raw: str) -> ModelGradingOutput:
    """모델 응답이 비어 있거나 채점 형식에 맞지 않으면 ValueError를 발생시킨다."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("채점 모델 응답이 비어 있습니다.")

    try:
        return ModelGradingOutput.model_validate_json(raw)
    except ValidationError as exc:
        raise ValueError("채점 모델 응답 형식이 올바르지 않습니다.") from exc