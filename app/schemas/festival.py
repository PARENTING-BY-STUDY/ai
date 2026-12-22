"""AI-API-004 · 수확제 콘텐츠 생성 스키마

- Spring ↔ FastAPI 요청·응답은 CamelModel을 상속해 JSON을 camelCase로 직렬화한다.
- LLM 출력 모델은 항목 하나가 깨져도 나머지 정상 항목을 살릴 수 있도록 느슨하게 읽고,
  실제 구조·정답·원문 근거 검증은 validators/festival_validator.py에서 수행한다.
"""

from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
)

from app.schemas.base import CamelModel

# 종목별 1경기 필수 수량 (AI-API-004 명세 기준)
SPEED_BINGO_TERM_COUNT = 9
PINPOINT_PROBLEM_COUNT = 3
SPEED_BELL_PAIR_COUNT = 10
SPEED_BELL_MATCH_COUNT = 5
WORD_PUZZLE_PROBLEM_COUNT = 3


# ==================================================
# 코드 값
# ==================================================


class FestivalEventType(StrEnum):
    """수확제 4종목 코드 (FES-API-001, AI-API-004)."""

    SPEED_BINGO = "SPEED_BINGO"
    PINPOINT = "PINPOINT"
    SPEED_BELL = "SPEED_BELL"
    WORD_PUZZLE = "WORD_PUZZLE"


# ==================================================
# Spring ↔ FastAPI 요청
# ==================================================


def _clean_ids(values: list[str]) -> list[str]:
    """공백을 지우고 빈 값은 오류로 처리하며, 중복은 첫 항목만 남긴다(순서 유지)."""
    cleaned: list[str] = []
    for value in values:
        stripped = value.strip()
        if not stripped:
            raise ValueError("빈 ID가 있습니다.")
        if stripped not in cleaned:
            cleaned.append(stripped)
    return cleaned


IdText = Annotated[str, Field(min_length=1, max_length=64)]


class FestivalContentRequest(CamelModel):
    """POST /internal/ai/v1/festival-content-generations 요청 본문."""

    game_id: IdText = Field(examples=["game-1"])
    year: int = Field(ge=1, le=6, examples=[1])
    event_type: FestivalEventType = Field(examples=["PINPOINT"])
    subtopic_ids: list[IdText] = Field(min_length=1, max_length=100, examples=[["topic-1", "topic-2"]])

    @field_validator("year", mode="before")
    @classmethod
    def _reject_bool_year(cls, value: Any) -> Any:
        # Python에서 bool은 int 하위 타입이므로 true/false가 1년 차로 통과하는 것을 막는다.
        if isinstance(value, bool):
            raise ValueError("year는 1~6 사이의 정수여야 합니다.")
        return value

    @field_validator("game_id")
    @classmethod
    def _not_blank_game_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("gameId가 비어 있습니다.")
        return stripped

    @field_validator("subtopic_ids")
    @classmethod
    def _clean_subtopic_ids(cls, values: list[str]) -> list[str]:
        return _clean_ids(values)


# ==================================================
# Spring ↔ FastAPI 응답
# ==================================================


class SourceRef(CamelModel):
    """원문 근거 1건."""

    document_id: str
    locator_id: str
    locator: str


class SpeedBingoTerm(CamelModel):
    """스피드 빙고 용어·설명 1개."""

    term: str
    definition: str
    sources: list[SourceRef]


class SpeedBingoContent(CamelModel):
    """스피드 빙고 3×3 용어판·설명 9개."""

    terms: list[SpeedBingoTerm]


class PinpointSentence(CamelModel):
    """핀포인트 주장 문장 1개."""

    sentence_id: str
    text: str


class PinpointEvidence(CamelModel):
    """핀포인트 반박 근거 후보 1개."""

    evidence_id: str
    excerpt: str
    sources: list[SourceRef]


class PinpointProblem(CamelModel):
    """핀포인트 1문제 (주장 3문장, 오답 문장, 반박 근거 후보, 정답 근거, 해설)."""

    sentences: list[PinpointSentence]
    wrong_sentence_id: str
    evidences: list[PinpointEvidence]
    correct_evidence_id: str
    explanation: str


class PinpointContent(CamelModel):
    """핀포인트 경기당 3문제."""

    problems: list[PinpointProblem]


class SpeedBellPair(CamelModel):
    """스피드벨 질문·정답 카드쌍 1개."""

    question: str
    answer: str
    is_match: bool
    sources: list[SourceRef]


class SpeedBellContent(CamelModel):
    """스피드벨 카드 10쌍 (5쌍 일치, 5쌍 불일치)."""

    pairs: list[SpeedBellPair]


class WordPuzzleChip(CamelModel):
    """워드 퍼즐 단어 칩 1개."""

    chip_id: str
    text: str


class WordPuzzleProblem(CamelModel):
    """워드 퍼즐 1문제 (두 빈칸 템플릿, 단어 칩 목록, 정답 칩 2개, 원문 출처)."""

    template: str
    chips: list[WordPuzzleChip]
    correct_blank1_chip_id: str
    correct_blank2_chip_id: str
    sources: list[SourceRef]


class WordPuzzleContent(CamelModel):
    """워드 퍼즐 경기당 3문제."""

    problems: list[WordPuzzleProblem]


FestivalContent = SpeedBingoContent | PinpointContent | SpeedBellContent | WordPuzzleContent


class FestivalContentResponse(CamelModel):
    """200 응답: { year, eventType, content }"""

    year: int
    event_type: FestivalEventType
    content: FestivalContent


class ErrorResponse(CamelModel):
    """명세 공통 오류 형식: { statusCode, businessCode, message }"""

    status_code: int
    business_code: str
    message: str


# ==================================================
# LLM 출력 모델 (느슨한 파싱용)
# ==================================================


def _to_str_list(value: Any) -> Any:
    if value is None:
        return []
    if isinstance(value, (str, int)):
        return [str(value)]
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return value


def _to_str(value: Any) -> Any:
    if value is None:
        return ""
    return str(value) if isinstance(value, int) else value


def _none_to_list(value: Any) -> Any:
    return [] if value is None else value


def _to_optional_bool(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return None


StrList = Annotated[list[str], BeforeValidator(_to_str_list)]
LooseStr = Annotated[str, BeforeValidator(_to_str)]
LooseBool = Annotated[bool | None, BeforeValidator(_to_optional_bool)]


class _LlmModel(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    _malformed: bool = PrivateAttr(default=False)

    @property
    def is_malformed(self) -> bool:
        return self._malformed

    @classmethod
    def malformed(cls) -> Self:
        item = cls()
        item._malformed = True
        return item


def _lenient_items(model: type[_LlmModel]) -> BeforeValidator:
    """목록 안 항목 하나가 깨져도 전체 응답을 버리지 않고 해당 항목만 malformed로 표시한다."""

    def convert(value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        items = []
        for raw in value:
            try:
                items.append(model.model_validate(raw))
            except ValidationError:
                items.append(model.malformed())
        return items

    return BeforeValidator(convert)


class LlmSpeedBingoTerm(_LlmModel):
    term: LooseStr = ""
    definition: LooseStr = ""
    locator_ids: StrList = Field(default_factory=list)


class LlmSpeedBingoOutput(_LlmModel):
    terms: Annotated[list[LlmSpeedBingoTerm], _lenient_items(LlmSpeedBingoTerm)] = Field(default_factory=list)


class LlmPinpointSentence(_LlmModel):
    sentence_id: LooseStr = ""
    text: LooseStr = ""


class LlmPinpointEvidence(_LlmModel):
    evidence_id: LooseStr = ""
    excerpt: LooseStr = ""
    locator_ids: StrList = Field(default_factory=list)


class LlmPinpointProblem(_LlmModel):
    sentences: Annotated[list[LlmPinpointSentence], BeforeValidator(_none_to_list)] = Field(default_factory=list)
    wrong_sentence_id: LooseStr = ""
    evidences: Annotated[list[LlmPinpointEvidence], BeforeValidator(_none_to_list)] = Field(default_factory=list)
    correct_evidence_id: LooseStr = ""
    explanation: LooseStr = ""


class LlmPinpointOutput(_LlmModel):
    problems: Annotated[list[LlmPinpointProblem], _lenient_items(LlmPinpointProblem)] = Field(default_factory=list)


class LlmSpeedBellPair(_LlmModel):
    question: LooseStr = ""
    answer: LooseStr = ""
    is_match: LooseBool = None
    locator_ids: StrList = Field(default_factory=list)


class LlmSpeedBellOutput(_LlmModel):
    pairs: Annotated[list[LlmSpeedBellPair], _lenient_items(LlmSpeedBellPair)] = Field(default_factory=list)


class LlmWordPuzzleChip(_LlmModel):
    chip_id: LooseStr = ""
    text: LooseStr = ""


class LlmWordPuzzleProblem(_LlmModel):
    template: LooseStr = ""
    chips: Annotated[list[LlmWordPuzzleChip], BeforeValidator(_none_to_list)] = Field(default_factory=list)
    correct_blank1_chip_id: LooseStr = ""
    correct_blank2_chip_id: LooseStr = ""
    locator_ids: StrList = Field(default_factory=list)


class LlmWordPuzzleOutput(_LlmModel):
    problems: Annotated[list[LlmWordPuzzleProblem], _lenient_items(LlmWordPuzzleProblem)] = Field(default_factory=list)
