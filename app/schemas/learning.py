"""AI-API-003 · 소주제 학습 콘텐츠 생성 스키마

- Spring ↔ FastAPI 요청·응답: CamelModel을 상속해 JSON은 camelCase(subtopicId)로 주고받는다.
  단, 명세의 questions 키는 유형 코드(TIMER_OX, MULTIPLE_CHOICE, SUBJECTIVE)를 그대로 쓰므로 별칭을 따로 준다.
- LLM 출력: LLM에게 받는 JSON 형식. Spring과 주고받지 않으므로 snake_case를 그대로 쓴다.
  LLM 출력은 일부러 느슨하게 받는다(값이 틀려도 통째로 실패하지 않게). 내용 검증은 validators에서 한다.

명세: https://app.notion.com/p/ea74f3074f2e8210a4db81a4b9703f6a
"""

from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.schemas.base import CamelModel

# 활동(문항 유형)별 최대 문항 수. 명세 비고 "활동별 최대 10문항".
MAX_QUESTIONS_PER_KIND = 10


# ==================================================
# 코드 값
# ==================================================


class NoteBlockType(StrEnum):
    """정리 노트 칸 9종(DOC-API-015 비고의 순서).

    명세 예시에는 QA만 있어서 나머지 이름은 같은 형식(대문자+밑줄)으로 정했다(2026-12-18).
    노트 열람(DOC-API-015)과 프론트도 이 값을 그대로 쓴다.
    """

    QA = "QA"  # 문답
    CONCEPT_MAP = "CONCEPT_MAP"  # 개념도
    COMPARISON_TABLE = "COMPARISON_TABLE"  # 비교표
    TIMELINE = "TIMELINE"  # 연표
    FORMULA_EXAMPLE = "FORMULA_EXAMPLE"  # 공식+예시
    PASSAGE_EXPLANATION = "PASSAGE_EXPLANATION"  # 구절+풀이
    CODE_OUTPUT = "CODE_OUTPUT"  # 코드+출력
    CONFUSION = "CONFUSION"  # 헷갈림
    SUMMARY = "SUMMARY"  # 요약


class QuestionKind(StrEnum):
    """이 API가 만드는 문항 유형. 플래시카드는 게임(Spring)이 노트 문답으로 구성하므로 여기 없다."""

    TIMER_OX = "TIMER_OX"
    MULTIPLE_CHOICE = "MULTIPLE_CHOICE"
    SUBJECTIVE = "SUBJECTIVE"


class SubjectiveType(StrEnum):
    """주관식 유형: 정의형·적용형·비교형 중 하나(명세 비고)."""

    DEFINITION = "DEFINITION"
    APPLICATION = "APPLICATION"
    COMPARISON = "COMPARISON"


# ==================================================
# Spring ↔ FastAPI 요청
# ==================================================


def _clean_ids(values: list[str]) -> list[str]:
    """공백을 지우고, 빈 값은 오류로, 중복은 처음 것만 남긴다(순서 유지)."""
    cleaned: list[str] = []
    for value in values:
        value = value.strip()
        if not value:
            raise ValueError("빈 ID가 있습니다.")
        if value not in cleaned:
            cleaned.append(value)
    return cleaned


# ID 하나의 길이 제한. 비정상적으로 긴 값이 로그·프롬프트로 흘러가지 않게 막는다.
IdText = Annotated[str, Field(min_length=1, max_length=64)]


class SubtopicContentRequest(CamelModel):
    """POST /internal/ai/v1/subtopic-content-generations 요청 본문."""

    subtopic_id: IdText = Field(examples=["topic-1"])
    # 명세(DEC-AI-002): 근거로 쓸 공통 자료 번호(tbl_source.source_id) 문자열 목록.
    # 이 목록 밖의 자료는 근거로 쓰지 않는다(AGENTS.md: 허용 범위를 넓히지 않는다).
    document_ids: list[IdText] = Field(min_length=1, max_length=20, examples=[["50"]])
    # 소주제에 속한 개념 ID. 커리큘럼(DOC-API-013)이 소주제당 2~4개로 정하지만 여유를 둔다.
    concept_refs: list[IdText] = Field(min_length=1, max_length=20, examples=[["concept-1"]])

    @field_validator("subtopic_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("subtopicId가 비어 있습니다.")
        return value

    @field_validator("document_ids", "concept_refs")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        return _clean_ids(values)


# ==================================================
# Spring ↔ FastAPI 응답
# ==================================================


class SourceRef(CamelModel):
    """원문 근거 1개. locatorId는 tbl_source_locator의 ID, locator는 사람이 읽는 위치(예: p.3)."""

    document_id: str
    locator_id: str
    locator: str


class NoteBlock(CamelModel):
    """정리 노트 칸 1개. blockRef는 이 응답 안에서만 쓰는 식별자(저장 시 Spring이 block_id로 매핑)."""

    block_ref: str
    type: NoteBlockType
    # 명세: 칸별 세부 필드는 구현 중 확정하고 type·content·sources만 고정 → 지금은 문자열 하나.
    content: str
    sources: list[SourceRef]


class NoteChapter(CamelModel):
    blocks: list[NoteBlock]


class _QuestionBase(CamelModel):
    """모든 문항의 공통 필드."""

    prompt: str
    concept_refs: list[str]
    note_block_ref: str
    sources: list[SourceRef]


class OxQuestion(_QuestionBase):
    """타이머 O/X. answer가 true면 O, false면 X."""

    answer: bool


class ChoiceOption(CamelModel):
    text: str
    is_correct: bool


class MultipleChoiceQuestion(_QuestionBase):
    """4지선다. 보기 4개 중 정답 1개."""

    options: list[ChoiceOption]


class GradingData(CamelModel):
    """주관식 채점 자료. 주관식 AI 채점(AI-API-007)이 이 값을 기준으로 채점한다."""

    reference_answer: str
    grading_criteria: str
    keywords: list[str]


class SubjectiveQuestion(_QuestionBase):
    type: SubjectiveType
    grading_data: GradingData


class GeneratedQuestions(CamelModel):
    # 명세 JSON 키가 유형 코드 그대로라서 camelCase 자동 변환 대신 별칭을 직접 준다.
    timer_ox: list[OxQuestion] = Field(default_factory=list, alias="TIMER_OX")
    multiple_choice: list[MultipleChoiceQuestion] = Field(default_factory=list, alias="MULTIPLE_CHOICE")
    subjective: list[SubjectiveQuestion] = Field(default_factory=list, alias="SUBJECTIVE")


class SubtopicContentResponse(CamelModel):
    """200 응답: { subtopicId, noteChapter, questions }"""

    subtopic_id: str
    note_chapter: NoteChapter
    questions: GeneratedQuestions


class ErrorResponse(CamelModel):
    """명세 공통 오류 형식: { statusCode, businessCode, message }

    AI-API-002 브랜치에도 같은 모델이 있다. 두 브랜치가 develop에 합쳐진 뒤 공통 위치로 옮긴다.
    """

    status_code: int
    business_code: str
    message: str


# ==================================================
# LLM 출력 형식
# ==================================================
# - 모르는 필드는 무시한다(extra="ignore").
# - 값이 비거나 틀려도 여기서는 통과시키고, validators에서 항목 단위로 걸러 낸다.
#   (한 문항이 틀렸다고 전체 응답을 버리면 근거 누락 문항만 재생성한다는 규칙(DEC-AI-003)을 지킬 수 없다.)
# - JSON 자체가 깨졌거나 최상위 구조가 틀릴 때만 형식 오류 → 서비스가 다시 요청한다.


def _to_str_list(value: Any) -> Any:
    # LLM이 ID를 숫자(101)나 문자열 하나("loc-1")로 줄 때가 있어 문자열 목록으로 맞춘다.
    if isinstance(value, (str, int)):
        return [str(value)]
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    return value


def _to_str(value: Any) -> Any:
    # 숫자 ID(1) → "1", null → ""
    if value is None:
        return ""
    return str(value) if isinstance(value, int) else value


StrList = Annotated[list[str], BeforeValidator(_to_str_list)]
LooseStr = Annotated[str, BeforeValidator(_to_str)]


class _LlmModel(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class LlmNoteBlock(_LlmModel):
    block_ref: LooseStr = ""
    # 9종 밖의 값이 와도 형식 오류로 보지 않고 validators에서 그 칸만 버린다.
    type: LooseStr = ""
    content: LooseStr = ""
    locator_ids: StrList = Field(default_factory=list)


class LlmOption(_LlmModel):
    text: LooseStr = ""
    is_correct: bool = False


class LlmQuestion(_LlmModel):
    """세 유형의 필드를 모두 가진 느슨한 문항. 유형별 필수 값은 validators에서 확인한다."""

    prompt: LooseStr = ""
    concept_refs: StrList = Field(default_factory=list)
    note_block_ref: LooseStr = ""
    locator_ids: StrList = Field(default_factory=list)
    # TIMER_OX
    answer: bool | None = None
    # MULTIPLE_CHOICE
    options: list[LlmOption] = Field(default_factory=list)
    # SUBJECTIVE
    type: LooseStr = ""
    reference_answer: LooseStr = ""
    grading_criteria: LooseStr = ""
    keywords: StrList = Field(default_factory=list)


class LlmContentOutput(_LlmModel):
    """첫 생성 호출에서 LLM이 돌려주는 JSON 전체."""

    note_blocks: list[LlmNoteBlock] = Field(default_factory=list)
    timer_ox: list[LlmQuestion] = Field(default_factory=list)
    multiple_choice: list[LlmQuestion] = Field(default_factory=list)
    subjective: list[LlmQuestion] = Field(default_factory=list)

    def questions_of(self, kind: QuestionKind) -> list[LlmQuestion]:
        return {
            QuestionKind.TIMER_OX: self.timer_ox,
            QuestionKind.MULTIPLE_CHOICE: self.multiple_choice,
            QuestionKind.SUBJECTIVE: self.subjective,
        }[kind]


class LlmRegenerationOutput(_LlmModel):
    """근거 누락 문항 재생성 호출에서 LLM이 돌려주는 JSON. 한 번에 한 유형만 다시 만든다."""

    questions: list[LlmQuestion] = Field(default_factory=list)
