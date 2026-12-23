"""AI-API-003 · 소주제 학습 콘텐츠 생성 스키마

- Spring ↔ FastAPI 요청·응답: CamelModel을 상속해 JSON은 camelCase(subtopicId)로 주고받는다.
  단, 명세의 questions 키는 유형 코드(TIMER_OX, MULTIPLE_CHOICE, SUBJECTIVE)를 그대로 쓰므로 별칭을 따로 준다.
- LLM 출력: LLM에게 받는 JSON 형식. Spring과 주고받지 않으므로 snake_case를 그대로 쓴다.
  LLM 출력은 일부러 느슨하게 받는다(값이 틀려도 통째로 실패하지 않게). 내용 검증은 validators에서 한다.

명세: https://app.notion.com/p/ea74f3074f2e8210a4db81a4b9703f6a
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

# 활동(문항 유형)별 최대 문항 수. 명세 비고 "활동별 최대 10문항".
MAX_QUESTIONS_PER_KIND = 10


# ==================================================
# 코드 값
# ==================================================


class NoteBlockType(StrEnum):
    """정리 노트 칸 9종(DOC-API-015 비고의 순서).

    값은 ERD tbl_note_block.block_type의 CHECK 제약과 같아야 한다. 다르면 저장 시 제약 조건에 걸린다.
    노트 열람(DOC-API-015)과 프론트도 이 값을 그대로 쓴다.
    """

    QA = "QA"  # 문답
    CONCEPT_MAP = "CONCEPT_MAP"  # 개념도
    COMPARISON_TABLE = "COMPARISON_TABLE"  # 비교표
    TIMELINE = "TIMELINE"  # 연표
    FORMULA_EXAMPLE = "FORMULA_EXAMPLE"  # 공식+예시
    EXCERPT_EXPLANATION = "EXCERPT_EXPLANATION"  # 구절+풀이
    CODE_OUTPUT = "CODE_OUTPUT"  # 코드+출력
    COMMON_CONFUSION = "COMMON_CONFUSION"  # 헷갈림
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


# 개념 ID는 AI-API-002가 개념 이름으로 만든 키다. 그쪽에서 저장하는 최대 길이(100자)와 같아야 한다.
ConceptRefText = Annotated[str, Field(min_length=1, max_length=100)]


class SubtopicContentRequest(CamelModel):
    """POST /internal/ai/v1/subtopic-content-generations 요청 본문."""

    # 소주제 번호(tbl_subtopic.subtopic_id) 문자열. 결과를 이 번호로 저장하므로 숫자가 아니면 400이다.
    subtopic_id: str = Field(pattern=r"^\d{1,18}$", examples=["1"])
    # 명세(DEC-AI-002): 근거로 쓸 공통 자료 번호(tbl_source.source_id) 문자열 목록.
    # 이 목록 밖의 자료는 근거로 쓰지 않는다(AGENTS.md: 허용 범위를 넓히지 않는다).
    document_ids: list[IdText] = Field(min_length=1, max_length=20, examples=[["50"]])
    # 소주제에 속한 개념 ID. 커리큘럼(DOC-API-013)이 소주제당 2~4개로 정하지만 여유를 둔다.
    concept_refs: list[ConceptRefText] = Field(min_length=1, max_length=20, examples=[["concept-1"]])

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
    # 같은 개념을 묻는 심화 문제. 원문항당 최대 1개이고, 만들지 못했으면 None이다. (ERD-04)
    advanced: OxQuestion | None = None


class ChoiceOption(CamelModel):
    text: str
    is_correct: bool


class MultipleChoiceQuestion(_QuestionBase):
    """4지선다. 보기 4개 중 정답 1개."""

    options: list[ChoiceOption]
    advanced: MultipleChoiceQuestion | None = None


class GradingData(CamelModel):
    """주관식 채점 자료. 주관식 AI 채점(AI-API-007)이 이 값을 기준으로 채점한다."""

    reference_answer: str
    grading_criteria: str
    keywords: list[str]


class SubjectiveQuestion(_QuestionBase):
    type: SubjectiveType
    grading_data: GradingData
    advanced: SubjectiveQuestion | None = None


class GeneratedQuestions(CamelModel):
    # 명세 JSON 키가 유형 코드 그대로라서 camelCase 자동 변환 대신 별칭을 직접 준다.
    timer_ox: list[OxQuestion] = Field(default_factory=list, alias="TIMER_OX")
    multiple_choice: list[MultipleChoiceQuestion] = Field(default_factory=list, alias="MULTIPLE_CHOICE")
    subjective: list[SubjectiveQuestion] = Field(default_factory=list, alias="SUBJECTIVE")


class SubtopicContentResponse(CamelModel):
    """202 접수 응답. 생성 결과는 DB에 저장하고 완료 콜백으로 알린다. (AI-API-003, AI-API-006)"""

    subtopic_id: str


class SubtopicContent(CamelModel):
    """검증을 통과해 저장할 소주제 콘텐츠."""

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
    # default_factory=list는 필드를 생략했을 때만 적용된다. 명시적인 null은 타입 검사 전에 []로 바꾼다.
    # 그래야 응답 전체를 파싱한 뒤 locator_ids가 빈 문항만 근거 누락으로 분류해 다시 만들 수 있다. (AI-API-003)
    if value is None:
        return []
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


def _none_to_list(value: Any) -> Any:
    return [] if value is None else value


def _to_index(value: Any) -> Any:
    # false/true가 0/1번 항목으로 연결되는 것을 막는다. (AI-API-003)
    if value is None or type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return value
    raise ValueError("번호는 0 이상의 정수여야 합니다.")


StrList = Annotated[list[str], BeforeValidator(_to_str_list)]
LooseStr = Annotated[str, BeforeValidator(_to_str)]
# 프롬프트에 적어 준 항목 번호. 음수나 정수가 아닌 값은 그 항목만 malformed가 된다.
ItemIndex = Annotated[int | None, Field(ge=0), BeforeValidator(_to_index)]


class _LlmModel(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    # 항목 하나를 모델로 읽지 못했을 때 True. 응답 전체를 버리지 않고 이 항목만 걸러 내기 위한 표시다.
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
    """목록 안의 항목을 하나씩 읽는다. 읽지 못한 항목은 malformed 표시만 남기고 나머지는 살린다.

    한 문항의 값 하나가 틀렸다고 응답 전체가 형식 오류가 되면 정상 문항까지 다시 만들어야 한다.
    근거 누락·형식 불량 문항만 재생성한다는 규칙(AI-API-003 비고, DEC-AI-003)을 지키기 위해 항목 단위로 읽는다.
    목록 자리에 목록이 아닌 값이 오면 그대로 넘겨 최상위 형식 오류로 처리한다.
    """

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
    options: Annotated[list[LlmOption], BeforeValidator(_none_to_list)] = Field(default_factory=list)
    # SUBJECTIVE
    type: LooseStr = ""
    reference_answer: LooseStr = ""
    grading_criteria: LooseStr = ""
    keywords: StrList = Field(default_factory=list)


class LlmContentOutput(_LlmModel):
    """첫 생성 호출에서 LLM이 돌려주는 JSON 전체."""

    note_blocks: Annotated[list[LlmNoteBlock], _lenient_items(LlmNoteBlock)] = Field(default_factory=list)
    timer_ox: Annotated[list[LlmQuestion], _lenient_items(LlmQuestion)] = Field(default_factory=list)
    multiple_choice: Annotated[list[LlmQuestion], _lenient_items(LlmQuestion)] = Field(default_factory=list)
    subjective: Annotated[list[LlmQuestion], _lenient_items(LlmQuestion)] = Field(default_factory=list)

    def questions_of(self, kind: QuestionKind) -> list[LlmQuestion]:
        return {
            QuestionKind.TIMER_OX: self.timer_ox,
            QuestionKind.MULTIPLE_CHOICE: self.multiple_choice,
            QuestionKind.SUBJECTIVE: self.subjective,
        }[kind]


class LlmRegenerationOutput(_LlmModel):
    """근거 누락 문항 재생성 호출에서 LLM이 돌려주는 JSON. 한 번에 한 유형만 다시 만든다."""

    questions: Annotated[list[LlmQuestion], _lenient_items(LlmQuestion)] = Field(default_factory=list)


class LlmAdvancedQuestion(LlmQuestion):
    # 어느 원문항의 심화 문제인지 가리키는 번호. 프롬프트에 보여 준 번호와 같아야 한다.
    base_index: ItemIndex = None


class LlmAdvancedOutput(_LlmModel):
    """심화 문제 생성 호출에서 LLM이 돌려주는 JSON. 한 번에 한 유형만 만든다."""

    questions: Annotated[list[LlmAdvancedQuestion], _lenient_items(LlmAdvancedQuestion)] = Field(default_factory=list)


class OxVerdict(StrEnum):
    """O/X 문장을 근거 원문과 대조한 판정. 정답 true ⇔ SUPPORTED, false ⇔ REFUTED (AI-API-003 비고)."""

    SUPPORTED = "SUPPORTED"  # 원문이 문장을 참으로 확정
    REFUTED = "REFUTED"  # 원문이 문장을 거짓으로 확정
    UNCERTAIN = "UNCERTAIN"  # 원문만으로 참·거짓을 확정할 수 없음


class LlmOxVerdict(_LlmModel):
    index: ItemIndex = None
    verdict: LooseStr = ""


class LlmOxVerificationOutput(_LlmModel):
    """O/X 정답 검증 호출에서 LLM이 돌려주는 JSON. 읽지 못한 항목은 판정 없음(UNCERTAIN)으로 본다."""

    results: Annotated[list[LlmOxVerdict], _lenient_items(LlmOxVerdict)] = Field(default_factory=list)
