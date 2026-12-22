"""AI-API-004 · 수확제 콘텐츠 생성 서비스

처리 순서:
1. 허용된 subtopicIds 범위의 근거 원문·개념(빙고는 보충 용어 포함) 조회
2. 선택 종목 1종의 첫 생성 LLM 호출 (형식 오류 시 1회 재요청, 호출 실패 시 503)
3. 종목별 구조·정답·원문 근거 검증
4. 목표 수량 미달 시 최대 2회 심화·보충 생성 시도 (보충 중 장애는 중단하고 확보분 유지)
5. 빙고 용어 보충 및 같은 평가 범위 항목 반복 배치로 필수 수량 완성 (구성 불가 시 422)
"""

from collections.abc import Sequence
from typing import Protocol

from app.core.logging import logger
from app.prompts.festival.generation import (
    PROMPT_VERSION,
    RETRY_SUFFIX,
    build_festival_prompt,
    build_festival_supplement_prompt,
)
from app.repositories.festival_context_repository import (
    BingoFallbackTerm,
    FestivalConceptContext,
    FestivalContextRepository,
    FestivalEvidenceChunk,
)
from app.schemas.festival import (
    PINPOINT_PROBLEM_COUNT,
    SPEED_BELL_MATCH_COUNT,
    SPEED_BELL_PAIR_COUNT,
    SPEED_BINGO_TERM_COUNT,
    WORD_PUZZLE_PROBLEM_COUNT,
    FestivalContent,
    FestivalContentRequest,
    FestivalContentResponse,
    FestivalEventType,
    PinpointContent,
    PinpointProblem,
    SpeedBellContent,
    SpeedBellPair,
    SpeedBingoContent,
    SpeedBingoTerm,
    WordPuzzleContent,
    WordPuzzleProblem,
)
from app.validators.festival_validator import (
    FestivalValidationContext,
    LlmOutputFormatError,
    fill_pinpoint,
    fill_speed_bell,
    fill_speed_bingo,
    fill_word_puzzle,
    parse_festival_output,
    validate_pinpoint,
    validate_speed_bell,
    validate_speed_bingo,
    validate_word_puzzle,
)


class TextGenerator(Protocol):
    """LLM 호출 인터페이스 (app/clients/llm_client.py의 LlmClient와 동일)."""

    async def generate(self, prompt: str) -> str: ...


class FestivalContentError(Exception):
    """AI-API-004 명세 오류 응답에 대응한다."""

    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    @classmethod
    def unprocessable(cls) -> FestivalContentError:
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.")

    @classmethod
    def unavailable(cls) -> FestivalContentError:
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.")


def limit_evidence(evidence: Sequence[FestivalEvidenceChunk], max_chars: int) -> list[FestivalEvidenceChunk]:
    """원문 순서대로 max_chars 한도까지만 남긴다. 첫 조각이 길어도 근거 0개가 되지 않게 유지한다."""
    kept: list[FestivalEvidenceChunk] = []
    size = 0
    for chunk in evidence:
        if kept and size + len(chunk.content) > max_chars:
            break
        kept.append(chunk)
        size += len(chunk.content)
    return kept


class FestivalContentService:
    def __init__(
        self,
        llm: TextGenerator,
        contexts: FestivalContextRepository,
        *,
        supplement_rounds: int = 2,
        format_retries: int = 1,
        max_evidence_chars: int = 24_000,
    ):
        self.llm = llm
        self.contexts = contexts
        self.supplement_rounds = supplement_rounds
        self.format_retries = format_retries
        self.max_evidence_chars = max_evidence_chars

    async def generate(self, request: FestivalContentRequest) -> FestivalContentResponse:
        include_bingo_fallback = request.event_type is FestivalEventType.SPEED_BINGO
        try:
            loaded = await self.contexts.load_context(
                request.game_id,
                request.subtopic_ids,
                include_bingo_fallback=include_bingo_fallback,
            )
        except Exception as error:
            logger.exception(
                "수확제 출제 근거 조회 실패 gameId=%s year=%d eventType=%s",
                request.game_id,
                request.year,
                request.event_type.value,
            )
            raise FestivalContentError.unavailable() from error

        evidence = [chunk for chunk in loaded.evidence if chunk.content.strip()]
        if not evidence:
            raise FestivalContentError.unprocessable()

        evidence = limit_evidence(evidence, self.max_evidence_chars)
        validation = FestivalValidationContext.build(evidence)

        prompt = build_festival_prompt(request.event_type, request.year, loaded.concepts, evidence)
        first_output = await self._ask(request.event_type, prompt)

        content = await self._build_content(
            request.event_type,
            request.year,
            first_output,
            loaded.concepts,
            evidence,
            validation,
            loaded.bingo_fallback_terms,
        )

        logger.info(
            "수확제 콘텐츠 생성 완료 gameId=%s year=%d eventType=%s prompt=%s",
            request.game_id,
            request.year,
            request.event_type.value,
            PROMPT_VERSION,
        )
        return FestivalContentResponse(
            year=request.year,
            event_type=request.event_type,
            content=content,
        )

    async def _ask(self, event_type: FestivalEventType, prompt: str):
        """LLM을 호출하고 종목별 출력 모델로 파싱한다. 형식 오류면 format_retries만큼 다시 묻는다."""
        for attempt in range(self.format_retries + 1):
            try:
                raw = await self.llm.generate(prompt if attempt == 0 else prompt + RETRY_SUFFIX)
            except Exception as error:
                logger.warning("수확제 LLM 호출 실패: %s", type(error).__name__)
                raise FestivalContentError.unavailable() from error
            try:
                return parse_festival_output(event_type, raw)
            except LlmOutputFormatError as error:
                logger.warning("수확제 LLM 출력 형식 오류(%d회째): %s", attempt + 1, error)
        raise FestivalContentError.unavailable()

    async def _build_content(
        self,
        event_type: FestivalEventType,
        year: int,
        first_output,
        concepts: Sequence[FestivalConceptContext],
        evidence: Sequence[FestivalEvidenceChunk],
        validation: FestivalValidationContext,
        bingo_fallback_terms: Sequence[BingoFallbackTerm],
    ) -> FestivalContent:
        if event_type is FestivalEventType.SPEED_BINGO:
            return await self._build_speed_bingo(
                year, first_output.terms, concepts, evidence, validation, bingo_fallback_terms
            )
        if event_type is FestivalEventType.PINPOINT:
            return await self._build_pinpoint(year, first_output.problems, concepts, evidence, validation)
        if event_type is FestivalEventType.SPEED_BELL:
            return await self._build_speed_bell(year, first_output.pairs, concepts, evidence, validation)
        return await self._build_word_puzzle(year, first_output.problems, concepts, evidence, validation)

    async def _build_speed_bingo(
        self,
        year: int,
        initial_items,
        concepts: Sequence[FestivalConceptContext],
        evidence: Sequence[FestivalEvidenceChunk],
        validation: FestivalValidationContext,
        fallback_terms: Sequence[BingoFallbackTerm],
    ) -> SpeedBingoContent:
        valid: list[SpeedBingoTerm] = validate_speed_bingo(initial_items, validation)
        last_error: FestivalContentError | None = None
        for round_no in range(1, self.supplement_rounds + 1):
            missing = SPEED_BINGO_TERM_COUNT - len(valid)
            if missing <= 0:
                break
            prompt = build_festival_supplement_prompt(
                FestivalEventType.SPEED_BINGO,
                year,
                f"서로 다른 빙고 용어·설명 {missing}개",
                [item.term for item in valid],
                concepts,
                evidence,
            )
            try:
                extra = await self._ask(FestivalEventType.SPEED_BINGO, prompt)
            except FestivalContentError as error:
                logger.warning("스피드 빙고 보충 생성 중단(%d회째)", round_no)
                last_error = error
                break
            valid.extend(validate_speed_bingo(extra.terms, validation, existing=valid))

        filled = fill_speed_bingo(valid, fallback_terms, target=SPEED_BINGO_TERM_COUNT)
        if len(filled) < SPEED_BINGO_TERM_COUNT:
            if last_error is not None:
                raise last_error
            raise FestivalContentError.unprocessable()
        return SpeedBingoContent(terms=filled)

    async def _build_pinpoint(
        self,
        year: int,
        initial_items,
        concepts: Sequence[FestivalConceptContext],
        evidence: Sequence[FestivalEvidenceChunk],
        validation: FestivalValidationContext,
    ) -> PinpointContent:
        valid: list[PinpointProblem] = validate_pinpoint(initial_items, validation)
        last_error: FestivalContentError | None = None
        for round_no in range(1, self.supplement_rounds + 1):
            missing = PINPOINT_PROBLEM_COUNT - len(valid)
            if missing <= 0:
                break
            prompt = build_festival_supplement_prompt(
                FestivalEventType.PINPOINT,
                year,
                f"핀포인트 문제 {missing}개",
                [problem.explanation for problem in valid],
                concepts,
                evidence,
            )
            try:
                extra = await self._ask(FestivalEventType.PINPOINT, prompt)
            except FestivalContentError as error:
                logger.warning("핀포인트 보충 생성 중단(%d회째)", round_no)
                last_error = error
                break
            valid.extend(validate_pinpoint(extra.problems, validation, existing=valid))

        filled = fill_pinpoint(valid, target=PINPOINT_PROBLEM_COUNT)
        if len(filled) < PINPOINT_PROBLEM_COUNT:
            if last_error is not None:
                raise last_error
            raise FestivalContentError.unprocessable()
        return PinpointContent(problems=filled)

    async def _build_speed_bell(
        self,
        year: int,
        initial_items,
        concepts: Sequence[FestivalConceptContext],
        evidence: Sequence[FestivalEvidenceChunk],
        validation: FestivalValidationContext,
    ) -> SpeedBellContent:
        valid: list[SpeedBellPair] = validate_speed_bell(initial_items, validation)
        target_mismatch = SPEED_BELL_PAIR_COUNT - SPEED_BELL_MATCH_COUNT
        last_error: FestivalContentError | None = None
        for round_no in range(1, self.supplement_rounds + 1):
            match_count = sum(1 for pair in valid if pair.is_match)
            mismatch_count = len(valid) - match_count
            need_match = max(SPEED_BELL_MATCH_COUNT - match_count, 0)
            need_mismatch = max(target_mismatch - mismatch_count, 0)
            if need_match == 0 and need_mismatch == 0:
                break
            prompt = build_festival_supplement_prompt(
                FestivalEventType.SPEED_BELL,
                year,
                f"일치(is_match=true) {need_match}쌍, 불일치(is_match=false) {need_mismatch}쌍",
                [f"{pair.question} / {pair.answer} ({pair.is_match})" for pair in valid],
                concepts,
                evidence,
            )
            try:
                extra = await self._ask(FestivalEventType.SPEED_BELL, prompt)
            except FestivalContentError as error:
                logger.warning("스피드벨 보충 생성 중단(%d회째)", round_no)
                last_error = error
                break
            valid.extend(validate_speed_bell(extra.pairs, validation, existing=valid))

        filled = fill_speed_bell(
            valid,
            target_total=SPEED_BELL_PAIR_COUNT,
            target_match=SPEED_BELL_MATCH_COUNT,
        )
        if len(filled) < SPEED_BELL_PAIR_COUNT:
            if last_error is not None:
                raise last_error
            raise FestivalContentError.unprocessable()
        return SpeedBellContent(pairs=filled)

    async def _build_word_puzzle(
        self,
        year: int,
        initial_items,
        concepts: Sequence[FestivalConceptContext],
        evidence: Sequence[FestivalEvidenceChunk],
        validation: FestivalValidationContext,
    ) -> WordPuzzleContent:
        valid: list[WordPuzzleProblem] = validate_word_puzzle(initial_items, validation)
        last_error: FestivalContentError | None = None
        for round_no in range(1, self.supplement_rounds + 1):
            missing = WORD_PUZZLE_PROBLEM_COUNT - len(valid)
            if missing <= 0:
                break
            prompt = build_festival_supplement_prompt(
                FestivalEventType.WORD_PUZZLE,
                year,
                f"워드 퍼즐 문제 {missing}개",
                [problem.template for problem in valid],
                concepts,
                evidence,
            )
            try:
                extra = await self._ask(FestivalEventType.WORD_PUZZLE, prompt)
            except FestivalContentError as error:
                logger.warning("워드 퍼즐 보충 생성 중단(%d회째)", round_no)
                last_error = error
                break
            valid.extend(validate_word_puzzle(extra.problems, validation, existing=valid))

        filled = fill_word_puzzle(valid, target=WORD_PUZZLE_PROBLEM_COUNT)
        if len(filled) < WORD_PUZZLE_PROBLEM_COUNT:
            if last_error is not None:
                raise last_error
            raise FestivalContentError.unprocessable()
        return WordPuzzleContent(problems=filled)
