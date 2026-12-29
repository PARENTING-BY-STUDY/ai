"""AI-API-003 · LLM 출력 형식·내용 검증

세 단계로 나눈다.
1. parse_*_output(): 문자열 → LLM 출력 모델. JSON이 아니거나 최상위 구조가 틀리면 LlmOutputFormatError.
   서비스는 이 오류를 받으면 LLM에 한 번 더 요청한다.
   목록 안의 항목 하나가 틀린 것은 형식 오류가 아니다. 그 항목만 malformed로 표시해 2단계에서 버린다.
2. validate_note() / validate_questions(): 항목 하나하나를 검사해 통과한 것만 응답 모델로 바꾼다.
   - 노트 칸: 9종 밖의 type, 빈 내용, 근거 없는 칸은 버린다.
   - 문항: 근거가 없거나(MISSING_EVIDENCE) 유형별 필수 값이 틀리면(INVALID) 버리고 사유를 남긴다.
     서비스는 이 사유로 버려진 문항만 다시 만든다(DEC-AI-003). 중복(DUPLICATE)은 다시 만들지 않는다.
3. apply_ox_verdicts(): O/X 문장을 근거 원문과 대조한 판정(별도 LLM 호출 결과)으로 정답을 확인한다.
   AI-API-003 비고 "O/X는 문장의 참·거짓이 원문 근거로 확정되는지 확인". 정답 O ⇔ SUPPORTED, X ⇔ REFUTED.
   맞지 않거나 원문으로 확정할 수 없으면(UNCERTAIN) ANSWER_MISMATCH로 버리고 재생성 대상으로 둔다.

심화 문제는 validate_advanced()가 2단계와 같은 검사에 더해 원문항 번호와 개념이 맞는지 확인한다.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ValidationError

from app.repositories.learning_context_repository import EvidenceChunk
from app.repositories.subjective_question_repository import StoredQuestion
from app.schemas.learning import (
    ChoiceOption,
    GradingData,
    LlmAdvancedOutput,
    LlmAdvancedQuestion,
    LlmContentOutput,
    LlmNoteBlock,
    LlmOxVerificationOutput,
    LlmQuestion,
    LlmRegenerationOutput,
    MultipleChoiceQuestion,
    NoteBlock,
    NoteBlockType,
    OxQuestion,
    OxVerdict,
    QuestionKind,
    SourceRef,
    SubjectiveQuestion,
    SubjectiveType,
)

# 길이 제한. LLM이 문단 전체를 복사하면 저장·화면 표시가 어려워서 너무 긴 항목은 버린다.
MAX_BLOCK_CONTENT_LENGTH = 1_000
MAX_PROMPT_LENGTH = 500
MAX_OPTION_LENGTH = 200
MAX_ANSWER_LENGTH = 1_000
MAX_KEYWORDS = 10

# ```json ... ``` 코드 블록. 프롬프트에서 금지해도 모델이 붙일 때가 있다.
_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
# 중복 비교용: 공백·문장부호 차이는 같은 문장으로 본다.
_NOT_WORD = re.compile(r"[\s\W_]+")


class LlmOutputFormatError(ValueError):
    """LLM 응답이 약속한 JSON 형식이 아님. 원문은 사용자 자료가 섞여 있을 수 있어 메시지에 넣지 않는다."""


class RejectReason(StrEnum):
    MISSING_EVIDENCE = "MISSING_EVIDENCE"  # 원문 근거가 없거나 입력에 없는 위치를 가리킴 → 재생성 대상
    INVALID = "INVALID"  # 유형별 필수 값 누락·불일치(보기 수, 정답 수 등) → 재생성 대상
    ANSWER_MISMATCH = "ANSWER_MISMATCH"  # O/X 정답이 근거 원문과 맞지 않거나 원문으로 확정되지 않음 → 재생성 대상
    DUPLICATE = "DUPLICATE"  # 이미 있는 문항과 같은 문장 → 버리기만 한다

    @property
    def regenerate(self) -> bool:
        return self is not RejectReason.DUPLICATE


@dataclass
class QuestionCheck:
    """한 유형의 검증 결과."""

    valid: list[BaseModel] = field(default_factory=list)
    rejected: list[tuple[RejectReason, str]] = field(default_factory=list)  # (사유, 설명) 로그용

    @property
    def regenerate_count(self) -> int:
        return sum(1 for reason, _ in self.rejected if reason.regenerate)


@dataclass(frozen=True)
class ValidationContext:
    """검증에 필요한 '허용된 값' 모음. 요청과 저장소 조회 결과로 만든다."""

    evidence: dict[str, EvidenceChunk]  # { locatorId: 원문 조각 }
    concept_refs: frozenset[str]  # 요청에 온 개념 ID
    block_refs: frozenset[str] = frozenset()  # 검증을 통과한 노트 칸 blockRef

    @classmethod
    def build(cls, evidence: Iterable[EvidenceChunk], concept_refs: Iterable[str]) -> ValidationContext:
        return cls({chunk.locator_id: chunk for chunk in evidence}, frozenset(concept_refs))

    def with_blocks(self, blocks: Iterable[NoteBlock]) -> ValidationContext:
        return ValidationContext(self.evidence, self.concept_refs, frozenset(b.block_ref for b in blocks))

    def sources(self, locator_ids: Sequence[str]) -> list[SourceRef]:
        """입력 원문에 실제로 있는 위치만 SourceRef로 바꾼다(중복 제거, 순서 유지).

        documentId와 locator(p.3)는 LLM이 쓴 값을 믿지 않고 저장소 값으로 채운다.
        """
        refs: list[SourceRef] = []
        seen: set[str] = set()
        for locator_id in locator_ids:
            chunk = self.evidence.get(locator_id)
            if chunk is None or locator_id in seen:
                continue
            seen.add(locator_id)
            refs.append(SourceRef(document_id=chunk.document_id, locator_id=chunk.locator_id, locator=chunk.locator))
        return refs


# ==================================================
# 1단계 · 문자열 → LLM 출력 모델
# ==================================================


def _load_json(raw: str) -> object:
    text = raw.strip()
    fenced = _CODE_FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise LlmOutputFormatError("JSON이 아닙니다.") from error


def parse_content_output(raw: str) -> LlmContentOutput:
    try:
        return LlmContentOutput.model_validate(_load_json(raw))
    except ValidationError as error:
        raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error


def parse_regeneration_output(raw: str) -> LlmRegenerationOutput:
    try:
        return LlmRegenerationOutput.model_validate(_load_json(raw))
    except ValidationError as error:
        raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error


def parse_advanced_output(raw: str) -> LlmAdvancedOutput:
    try:
        return LlmAdvancedOutput.model_validate(_load_json(raw))
    except ValidationError as error:
        raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error


def parse_ox_verification_output(raw: str) -> dict[int, OxVerdict]:
    """O/X 검증 응답 → { 문장 번호: 판정 }. 모르는 판정 값이나 읽지 못한 항목은 넣지 않는다(UNCERTAIN 취급)."""
    try:
        output = LlmOxVerificationOutput.model_validate(_load_json(raw))
    except ValidationError as error:
        raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error
    verdicts: dict[int, OxVerdict] = {}
    for result in output.results:
        if result.is_malformed or result.index is None or result.verdict not in OxVerdict.__members__:
            continue
        # setdefault는 문장 번호별 첫 판정을 보존한다. 이후 판정이 한 번이라도 다르면
        # UNCERTAIN을 유지해 apply_ox_verdicts에서 해당 문항만 재생성 대상으로 보낸다. (AI-API-003)
        verdict = OxVerdict(result.verdict)
        if verdicts.setdefault(result.index, verdict) != verdict:
            verdicts[result.index] = OxVerdict.UNCERTAIN
    return verdicts


# ==================================================
# 2단계 · 내용 검증
# ==================================================


def _normalize(text: str) -> str:
    return _NOT_WORD.sub("", text).casefold()


def validate_note(blocks: Sequence[LlmNoteBlock], context: ValidationContext) -> list[NoteBlock]:
    """노트 칸을 검사해 통과한 칸만 돌려준다. 버리는 것은 오류가 아니다(0칸이면 서비스가 422)."""
    result: list[NoteBlock] = []
    used_refs: set[str] = set()
    seen_contents: set[str] = set()
    for block in blocks:
        if not block.block_ref or block.block_ref in used_refs:
            continue  # blockRef가 없거나 겹치면 문항이 어느 칸을 가리키는지 알 수 없다.
        if block.type not in NoteBlockType.__members__:
            continue  # 9종 밖의 칸
        content_key = _normalize(block.content)
        if not content_key or len(block.content) > MAX_BLOCK_CONTENT_LENGTH or content_key in seen_contents:
            continue  # 빈 칸, 너무 긴 칸, 같은 내용 반복
        sources = context.sources(block.locator_ids)
        if not sources:
            continue  # 원문 근거 없는 칸은 저장하지 않는다.
        used_refs.add(block.block_ref)
        seen_contents.add(content_key)
        result.append(NoteBlock(block_ref=block.block_ref, type=NoteBlockType(block.type),
                                content=block.content, sources=sources))
    return result


def _check_common(item: LlmQuestion, context: ValidationContext) -> tuple[RejectReason, str] | None:
    """세 유형 공통 검사. 문제가 없으면 None."""
    if item.is_malformed:
        return RejectReason.INVALID, "문항 JSON 형식이 잘못되었습니다."
    if not item.prompt or len(item.prompt) > MAX_PROMPT_LENGTH:
        return RejectReason.INVALID, "문제 문장이 비었거나 너무 깁니다."
    concept_refs = [ref for ref in item.concept_refs if ref in context.concept_refs]
    if not concept_refs:
        return RejectReason.INVALID, "요청한 개념을 가리키지 않습니다."
    if item.note_block_ref not in context.block_refs:
        return RejectReason.INVALID, "존재하지 않는 노트 칸을 가리킵니다."
    if not context.sources(item.locator_ids):
        return RejectReason.MISSING_EVIDENCE, "원문 근거가 없습니다."
    return None


def _common_fields(item: LlmQuestion, context: ValidationContext) -> dict:
    # 요청 밖 개념 ID는 지우고(근거 범위를 넓히지 않음) 입력 순서를 유지한다.
    concept_refs = list(dict.fromkeys(ref for ref in item.concept_refs if ref in context.concept_refs))
    return {
        "prompt": item.prompt,
        "concept_refs": concept_refs,
        "note_block_ref": item.note_block_ref,
        "sources": context.sources(item.locator_ids),
    }


def _to_ox(item: LlmQuestion, context: ValidationContext) -> OxQuestion | str:
    if item.answer is None:
        return "O/X 정답(answer)이 없습니다."
    return OxQuestion(answer=item.answer, **_common_fields(item, context))


def _to_multiple_choice(item: LlmQuestion, context: ValidationContext) -> MultipleChoiceQuestion | str:
    options = item.options
    if len(options) != 4:
        return "보기가 4개가 아닙니다."
    if sum(option.is_correct for option in options) != 1:
        return "정답 보기가 정확히 1개가 아닙니다."
    texts = [_normalize(option.text) for option in options]
    if any(not text for text in texts) or len(set(texts)) != 4:
        return "빈 보기나 같은 보기가 있습니다."
    if any(len(option.text) > MAX_OPTION_LENGTH for option in options):
        return "보기가 너무 깁니다."
    return MultipleChoiceQuestion(
        options=[ChoiceOption(text=option.text, is_correct=option.is_correct) for option in options],
        **_common_fields(item, context),
    )


def _to_subjective(item: LlmQuestion, context: ValidationContext) -> SubjectiveQuestion | str:
    if item.type not in SubjectiveType.__members__:
        return "주관식 유형이 정의형·적용형·비교형이 아닙니다."
    if not item.reference_answer or len(item.reference_answer) > MAX_ANSWER_LENGTH:
        return "모범 답안이 비었거나 너무 깁니다."
    if not item.grading_criteria or len(item.grading_criteria) > MAX_ANSWER_LENGTH:
        return "채점 기준이 비었거나 너무 깁니다."
    keywords = list(dict.fromkeys(word.strip() for word in item.keywords if word.strip()))[:MAX_KEYWORDS]
    if not keywords:
        return "핵심어가 없습니다."
    return SubjectiveQuestion(
        type=SubjectiveType(item.type),
        grading_data=GradingData(
            reference_answer=item.reference_answer, grading_criteria=item.grading_criteria, keywords=keywords
        ),
        **_common_fields(item, context),
    )


_CONVERTERS = {
    QuestionKind.TIMER_OX: _to_ox,
    QuestionKind.MULTIPLE_CHOICE: _to_multiple_choice,
    QuestionKind.SUBJECTIVE: _to_subjective,
}


def validate_questions(
    kind: QuestionKind,
    items: Sequence[LlmQuestion],
    context: ValidationContext,
    existing: Sequence[BaseModel | StoredQuestion] = (),
) -> QuestionCheck:
    """한 유형의 문항을 검사한다.

    existing: 이미 있는 같은 유형 문항. 새 문항이 기존 문항과 겹치는지 확인할 때 넘긴다.
    - AI-API-003은 방금 만들어 통과한 문항(pydantic 모델)을 넘긴다.
    - AI-API-008은 DB에서 읽은 문항(StoredQuestion)을 넘긴다. 둘은 서로 다른 클래스라 타입에 모두 적는다.
    비교에는 두 클래스에 모두 있는 질문 문장(prompt)만 쓴다.
    """
    check = QuestionCheck()
    seen = {_normalize(question.prompt) for question in existing}
    for item in items:
        problem = _check_common(item, context)
        if problem is not None:
            check.rejected.append(problem)
            continue
        converted = _CONVERTERS[kind](item, context)
        if isinstance(converted, str):
            check.rejected.append((RejectReason.INVALID, converted))
            continue
        key = _normalize(converted.prompt)
        if key in seen:
            check.rejected.append((RejectReason.DUPLICATE, "같은 문항이 이미 있습니다."))
            continue
        seen.add(key)
        check.valid.append(converted)
    return check


def validate_advanced(
    kind: QuestionKind,
    items: Sequence[LlmAdvancedQuestion],
    bases: Mapping[int, BaseModel],
    context: ValidationContext,
    existing: Sequence[BaseModel],
) -> tuple[dict[int, BaseModel], list[str]]:
    """심화 문제를 검사해 ({ 원문항 번호: 심화 문제 }, 버린 사유)를 돌려준다.

    bases: 아직 심화 문제가 없는 원문항. 이 번호 밖이거나 이미 채운 번호의 문항은 버린다(원문항당 1개).
    existing: 같은 유형의 기본 문제와 이미 통과한 심화 문제. 같은 문장이 반복되는지 확인한다.
    """
    accepted: dict[int, BaseModel] = {}
    reasons: list[str] = []
    for item in items:
        base = bases.get(item.base_index)
        if base is None or item.base_index in accepted:
            reasons.append("원문항 번호(base_index)가 없거나 맞지 않습니다.")
            continue
        check = validate_questions(kind, [item], context, [*existing, *accepted.values()])
        if not check.valid:
            reasons += [text for _, text in check.rejected]
            continue
        question = check.valid[0]
        if not set(question.concept_refs) <= set(base.concept_refs):
            reasons.append("원문항에 없는 개념을 묻습니다.")
            continue
        accepted[item.base_index] = question
    return accepted, reasons


# O/X 정답이 원문과 맞지 않을 때 재생성 프롬프트에 보여 줄 사유
OX_MISMATCH_REASON = "정답(O/X)이 근거 원문과 맞지 않거나, 근거 원문만으로 참·거짓을 확정할 수 없습니다."


def ox_answer_matches(answer: bool, verdict: OxVerdict | None) -> bool:
    """정답 true(O)는 SUPPORTED, false(X)는 REFUTED일 때만 맞다. 판정이 없거나 UNCERTAIN이면 틀린 것으로 본다."""
    if answer:
        return verdict is OxVerdict.SUPPORTED
    return verdict is OxVerdict.REFUTED


def apply_ox_verdicts(check: QuestionCheck, verdicts: dict[int, OxVerdict]) -> None:
    """check.valid의 O/X 문항을 판정과 대조해, 맞지 않는 문항을 rejected로 옮긴다.

    verdicts의 번호는 check.valid의 순서(0부터)와 같다. 서비스가 그 순서로 검증 프롬프트를 만든다.
    """
    kept: list[BaseModel] = []
    for index, question in enumerate(check.valid):
        if isinstance(question, OxQuestion) and not ox_answer_matches(question.answer, verdicts.get(index)):
            check.rejected.append((RejectReason.ANSWER_MISMATCH, OX_MISMATCH_REASON))
            continue
        kept.append(question)
    check.valid = kept
