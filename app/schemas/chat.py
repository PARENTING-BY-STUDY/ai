"""AI-API-005 · 챗봇 요청 및 응답 모델."""

from typing import Annotated, Literal

from pydantic import Field, StrictInt, StringConstraints, field_validator, model_validator

from app.schemas.base import CamelModel

TopicCard = Literal["VILLAGE_NEWS", "FRIEND_STORY", "STUDY", "WORRY"]
Emotion = Literal["DEPRESSED", "ANGRY", "HAPPY", "NEUTRAL"]
GameYear = Annotated[StrictInt, Field(ge=1, le=6)]
GameMonth = Annotated[StrictInt, Field(ge=1, le=12)]
NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RecentRecord(CamelModel):
    type: NonBlank
    game_year: GameYear
    game_month: GameMonth
    summary: NonBlank


class ChatRequest(CamelModel):
    question: NonBlank
    topic_card: TopicCard
    document_ids: list[str]
    emotion: Emotion
    game_year: GameYear | None = None
    game_month: GameMonth | None = None
    recent_records: list[RecentRecord] = Field(default_factory=list, max_length=5)

    @field_validator("recent_records", mode="before")
    @classmethod
    def normalize_recent_records(cls, value):
        return [] if value is None else value

    @field_validator("document_ids")
    @classmethod
    def validate_document_ids(cls, values: list[str]) -> list[str]:
        # 공통 자료 번호는 PostgreSQL BIGINT와 동일한 정규 문자열이다. (DEC-AI-002)
        for value in values:
            if (not value.isascii() or not value.isdecimal() or len(value) > 19
                    or not 0 < int(value) <= 2**63 - 1 or str(int(value)) != value):
                raise ValueError("유효한 공통 자료 번호를 입력해 주세요.")
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def validate_topic_context(self):
        # 일상 대화의 빈 배열은 정상이며 학습 자료 검색으로 이어지지 않는다.
        if self.topic_card != "STUDY":
            if self.document_ids:
                raise ValueError("일상 대화의 documentIds는 빈 배열이어야 합니다.")
            if self.game_year is None or self.game_month is None:
                raise ValueError("일상 대화에는 현재 연차와 월이 필요합니다.")
        return self


class ChatSource(CamelModel):
    document_id: str
    chunk_id: str
    locator_id: str
    locator: str


class ChatResponse(CamelModel):
    answer: str
    sources: list[ChatSource]


class ChatErrorResponse(CamelModel):
    status_code: int
    business_code: str
    message: str


class ChatFieldError(CamelModel):
    field: str
    reason: str


class ChatValidationErrorResponse(ChatErrorResponse):
    field_errors: list[ChatFieldError]
