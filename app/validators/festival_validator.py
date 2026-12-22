"""AI-API-004 · 수확제 콘텐츠 출력 파싱·검증·부족분 보충

1. parse_festival_output(): 문자열 → 종목별 느슨한 LLM 모델 (형식 오류 시 LlmOutputFormatError)
2. validate_*(): 항목별 구조·정답 일관성·원문 근거(locatorId) 검증 및 중복 제거
3. fill_*(): 목표 수량 미달 시 빙고 용어 보충 및 같은 평가 범위 항목 반복 배치
"""

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pydantic import ValidationError

from app.repositories.festival_context_repository import (
    BingoFallbackTerm,
    FestivalEvidenceChunk,
)
from app.schemas.festival import (
    PINPOINT_PROBLEM_COUNT,
    SPEED_BELL_MATCH_COUNT,
    SPEED_BELL_PAIR_COUNT,
    SPEED_BINGO_TERM_COUNT,
    WORD_PUZZLE_PROBLEM_COUNT,
    FestivalEventType,
    LlmPinpointOutput,
    LlmPinpointProblem,
    LlmSpeedBellOutput,
    LlmSpeedBellPair,
    LlmSpeedBingoOutput,
    LlmSpeedBingoTerm,
    LlmWordPuzzleOutput,
    LlmWordPuzzleProblem,
    PinpointEvidence,
    PinpointProblem,
    PinpointSentence,
    SourceRef,
    SpeedBellPair,
    SpeedBingoTerm,
    WordPuzzleChip,
    WordPuzzleProblem,
)

MAX_TERM_LENGTH = 80
MAX_DEFINITION_LENGTH = 400
MAX_SENTENCE_LENGTH = 400
MAX_EXCERPT_LENGTH = 500
MAX_EXPLANATION_LENGTH = 600
MAX_CARD_TEXT_LENGTH = 300
MAX_TEMPLATE_LENGTH = 500
MAX_CHIP_LENGTH = 80

_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
_NOT_WORD = re.compile(r"[\s\W_]+")


class LlmOutputFormatError(ValueError):
    """LLM 응답이 약속한 JSON 형식이 아님. 원문 노출을 막기 위해 요약 사유만 담는다."""


@dataclass(frozen=True)
class FestivalValidationContext:
    """검증 시 허용된 원문 위치 사전. documentId와 locator는 저장소 값으로만 채운다."""

    evidence: dict[str, FestivalEvidenceChunk]

    @classmethod
    def build(cls, evidence: Iterable[FestivalEvidenceChunk]) -> FestivalValidationContext:
        return cls({chunk.locator_id: chunk for chunk in evidence})

    def sources(self, locator_ids: Sequence[str]) -> list[SourceRef]:
        refs: list[SourceRef] = []
        seen: set[str] = set()
        for locator_id in locator_ids:
            chunk = self.evidence.get(locator_id)
            if chunk is None or locator_id in seen:
                continue
            seen.add(locator_id)
            refs.append(SourceRef(document_id=chunk.document_id, locator_id=chunk.locator_id, locator=chunk.locator))
        return refs


def _load_json(raw: str) -> object:
    text = raw.strip()
    fenced = _CODE_FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise LlmOutputFormatError("JSON이 아닙니다.") from error


def _normalize(text: str) -> str:
    return _NOT_WORD.sub("", text).casefold()


_OUTPUT_MODELS = {
    FestivalEventType.SPEED_BINGO: LlmSpeedBingoOutput,
    FestivalEventType.PINPOINT: LlmPinpointOutput,
    FestivalEventType.SPEED_BELL: LlmSpeedBellOutput,
    FestivalEventType.WORD_PUZZLE: LlmWordPuzzleOutput,
}


def parse_festival_output(
    event_type: FestivalEventType,
    raw: str,
) -> LlmSpeedBingoOutput | LlmPinpointOutput | LlmSpeedBellOutput | LlmWordPuzzleOutput:
    model = _OUTPUT_MODELS[event_type]
    try:
        return model.model_validate(_load_json(raw))
    except ValidationError as error:
        raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error


# ==================================================
# 종목별 검증
# ==================================================


def validate_speed_bingo(
    items: Sequence[LlmSpeedBingoTerm],
    context: FestivalValidationContext,
    existing: Sequence[SpeedBingoTerm] = (),
) -> list[SpeedBingoTerm]:
    valid: list[SpeedBingoTerm] = []
    seen = {_normalize(item.term) for item in existing}
    for item in items:
        if item.is_malformed:
            continue
        term_key = _normalize(item.term)
        if not term_key or len(item.term) > MAX_TERM_LENGTH or term_key in seen:
            continue
        if not _normalize(item.definition) or len(item.definition) > MAX_DEFINITION_LENGTH:
            continue
        sources = context.sources(item.locator_ids)
        if not sources:
            continue
        seen.add(term_key)
        valid.append(SpeedBingoTerm(term=item.term, definition=item.definition, sources=sources))
    return valid


def validate_pinpoint(
    items: Sequence[LlmPinpointProblem],
    context: FestivalValidationContext,
    existing: Sequence[PinpointProblem] = (),
) -> list[PinpointProblem]:
    valid: list[PinpointProblem] = []
    seen = {
        _normalize(" ".join(sentence.text for sentence in problem.sentences))
        for problem in existing
    }
    for item in items:
        if item.is_malformed:
            continue
        if len(item.sentences) != 3:
            continue
        sentences: list[PinpointSentence] = []
        sentence_ids: set[str] = set()
        sentence_texts: set[str] = set()
        for sentence in item.sentences:
            text_key = _normalize(sentence.text)
            if (
                not sentence.sentence_id
                or sentence.sentence_id in sentence_ids
                or not text_key
                or len(sentence.text) > MAX_SENTENCE_LENGTH
                or text_key in sentence_texts
            ):
                break
            sentence_ids.add(sentence.sentence_id)
            sentence_texts.add(text_key)
            sentences.append(PinpointSentence(sentence_id=sentence.sentence_id, text=sentence.text))
        if len(sentences) != 3 or item.wrong_sentence_id not in sentence_ids:
            continue

        evidences: list[PinpointEvidence] = []
        evidence_ids: set[str] = set()
        for evidence in item.evidences:
            if (
                not evidence.evidence_id
                or evidence.evidence_id in evidence_ids
                or not _normalize(evidence.excerpt)
                or len(evidence.excerpt) > MAX_EXCERPT_LENGTH
            ):
                continue
            sources = context.sources(evidence.locator_ids)
            if not sources:
                continue
            evidence_ids.add(evidence.evidence_id)
            evidences.append(
                PinpointEvidence(evidence_id=evidence.evidence_id, excerpt=evidence.excerpt, sources=sources)
            )
        if not evidences or item.correct_evidence_id not in evidence_ids:
            continue
        if not _normalize(item.explanation) or len(item.explanation) > MAX_EXPLANATION_LENGTH:
            continue

        problem_key = _normalize(" ".join(sentence.text for sentence in sentences))
        if problem_key in seen:
            continue
        seen.add(problem_key)
        valid.append(
            PinpointProblem(
                sentences=sentences,
                wrong_sentence_id=item.wrong_sentence_id,
                evidences=evidences,
                correct_evidence_id=item.correct_evidence_id,
                explanation=item.explanation,
            )
        )
    return valid


def validate_speed_bell(
    items: Sequence[LlmSpeedBellPair],
    context: FestivalValidationContext,
    existing: Sequence[SpeedBellPair] = (),
) -> list[SpeedBellPair]:
    valid: list[SpeedBellPair] = []
    # 동일 질문·정답이 일치(true)/불일치(false)로 모순 출제되지 않도록 is_match를 제외하고 중복 검사한다.
    seen = {
        (_normalize(pair.question), _normalize(pair.answer))
        for pair in existing
    }
    for item in items:
        if item.is_malformed or item.is_match is None:
            continue
        q_key = _normalize(item.question)
        a_key = _normalize(item.answer)
        if not q_key or len(item.question) > MAX_CARD_TEXT_LENGTH:
            continue
        if not a_key or len(item.answer) > MAX_CARD_TEXT_LENGTH:
            continue
        sources = context.sources(item.locator_ids)
        if not sources:
            continue
        pair_key = (q_key, a_key)
        if pair_key in seen:
            continue
        seen.add(pair_key)
        valid.append(
            SpeedBellPair(question=item.question, answer=item.answer, is_match=item.is_match, sources=sources)
        )
    return valid


def validate_word_puzzle(
    items: Sequence[LlmWordPuzzleProblem],
    context: FestivalValidationContext,
    existing: Sequence[WordPuzzleProblem] = (),
) -> list[WordPuzzleProblem]:
    valid: list[WordPuzzleProblem] = []
    seen = {_normalize(problem.template) for problem in existing}
    for item in items:
        if item.is_malformed:
            continue
        template_key = _normalize(item.template)
        if not template_key or len(item.template) > MAX_TEMPLATE_LENGTH or template_key in seen:
            continue
        # 워드 퍼즐 템플릿은 정확히 두 빈칸([빈칸1], [빈칸2])을 모두 포함해야 한다.
        if item.template.count("[빈칸1]") != 1 or item.template.count("[빈칸2]") != 1:
            continue
        if len(item.chips) < 2:
            continue
        chips: list[WordPuzzleChip] = []
        chip_ids: set[str] = set()
        chip_texts: set[str] = set()
        for chip in item.chips:
            text_key = _normalize(chip.text)
            if (
                not chip.chip_id
                or chip.chip_id in chip_ids
                or not text_key
                or len(chip.text) > MAX_CHIP_LENGTH
                or text_key in chip_texts
            ):
                break
            chip_ids.add(chip.chip_id)
            chip_texts.add(text_key)
            chips.append(WordPuzzleChip(chip_id=chip.chip_id, text=chip.text))
        if len(chips) != len(item.chips):
            continue
        if (
            item.correct_blank1_chip_id not in chip_ids
            or item.correct_blank2_chip_id not in chip_ids
            or item.correct_blank1_chip_id == item.correct_blank2_chip_id
        ):
            continue
        sources = context.sources(item.locator_ids)
        if not sources:
            continue
        seen.add(template_key)
        valid.append(
            WordPuzzleProblem(
                template=item.template,
                chips=chips,
                correct_blank1_chip_id=item.correct_blank1_chip_id,
                correct_blank2_chip_id=item.correct_blank2_chip_id,
                sources=sources,
            )
        )
    return valid


# ==================================================
# 부족분 보충 및 반복 배치 (기획서 4-5, AI-API-004 비고)
# ==================================================


def fill_speed_bingo(
    terms: Sequence[SpeedBingoTerm],
    fallback_terms: Sequence[BingoFallbackTerm] = (),
    *,
    target: int = SPEED_BINGO_TERM_COUNT,
) -> list[SpeedBingoTerm]:
    """9개 미만이면 정리 노트·학습 문항 용어로 먼저 보충하고, 그래도 부족하면 반복 배치한다."""
    result = list(terms[:target])
    seen = {_normalize(item.term) for item in result}

    for fb in fallback_terms:
        if len(result) >= target:
            break
        key = _normalize(fb.term)
        if not key or key in seen or not _normalize(fb.definition):
            continue
        seen.add(key)
        result.append(
            SpeedBingoTerm(
                term=fb.term,
                definition=fb.definition,
                sources=[SourceRef(document_id=fb.document_id, locator_id=fb.locator_id, locator=fb.locator)],
            )
        )

    if not result:
        return []
    base = list(result)
    index = 0
    while len(result) < target:
        result.append(base[index % len(base)].model_copy(deep=True))
        index += 1
    return result


def fill_pinpoint(
    problems: Sequence[PinpointProblem],
    *,
    target: int = PINPOINT_PROBLEM_COUNT,
) -> list[PinpointProblem]:
    """유효 문제가 1개 이상이면 목표 수량까지 반복 배치한다."""
    if not problems:
        return []
    result = list(problems[:target])
    base = list(result)
    index = 0
    while len(result) < target:
        result.append(base[index % len(base)].model_copy(deep=True))
        index += 1
    return result


def fill_speed_bell(
    pairs: Sequence[SpeedBellPair],
    *,
    target_total: int = SPEED_BELL_PAIR_COUNT,
    target_match: int = SPEED_BELL_MATCH_COUNT,
) -> list[SpeedBellPair]:
    """일치·불일치 쌍이 각각 최소 1개 이상일 때 5쌍 일치 + 5쌍 불일치 총 10쌍을 맞춘다."""
    target_mismatch = target_total - target_match
    matches = [pair for pair in pairs if pair.is_match][:target_match]
    mismatches = [pair for pair in pairs if not pair.is_match][:target_mismatch]
    if not matches or not mismatches:
        return []

    base_match = list(matches)
    idx = 0
    while len(matches) < target_match:
        matches.append(base_match[idx % len(base_match)].model_copy(deep=True))
        idx += 1

    base_mismatch = list(mismatches)
    idx = 0
    while len(mismatches) < target_mismatch:
        mismatches.append(base_mismatch[idx % len(base_mismatch)].model_copy(deep=True))
        idx += 1

    # 일치·불일치 카드를 교차 배치해 초반에 한쪽으로 몰리지 않게 구성한다.
    interleaved: list[SpeedBellPair] = []
    for i in range(max(len(matches), len(mismatches))):
        if i < len(matches):
            interleaved.append(matches[i])
        if i < len(mismatches):
            interleaved.append(mismatches[i])
    return interleaved


def fill_word_puzzle(
    problems: Sequence[WordPuzzleProblem],
    *,
    target: int = WORD_PUZZLE_PROBLEM_COUNT,
) -> list[WordPuzzleProblem]:
    """유효 문제가 1개 이상이면 목표 수량까지 반복 배치한다."""
    if not problems:
        return []
    result = list(problems[:target])
    base = list(result)
    index = 0
    while len(result) < target:
        result.append(base[index % len(base)].model_copy(deep=True))
        index += 1
    return result
