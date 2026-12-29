"""AI-API-003 · 소주제 학습 콘텐츠 생성 처리 순서

0. 접수 전 검사(validate_request): 소주제·시도·개념이 맞지 않으면 400. 통과하면 202로 접수하고 아래는 백그라운드에서 실행
1. 근거 원문·개념 정보 조회 (이미 저장된 소주제면 생성을 건너뛴다)
2. LLM 1회 호출로 정리 노트 장 + 세 유형 문항 생성 (형식 오류면 1번 다시 묻기)
3. 노트 칸 검증 → 0칸이면 422
4. 문항 검증 → O/X는 정답을 근거 원문과 대조(LLM 판정 1회)
   → 근거 누락·형식 불량·정답 불일치 문항만 유형별로 최대 3회 재생성·재검증 (DEC-AI-003)
5. 끝내 실패한 문항은 빼고, 유형별 최대 10문항으로 자른다 → 문항이 0개면 422
6. 활동을 하나도 편성할 수 없으면 422
7. 통과한 기본 문제마다 같은 유형·같은 개념의 심화 문제 1개 생성(유형별 LLM 1회, 유형끼리는 동시에).
   Neo4j에서 여러 단계 떨어진 개념 관계를 찾아 재료로 쓴다(기획서 6-2). 없으면 조건·예외·혼동 개념으로 만든다.
   → 기본 문제와 같은 검증을 거치고, 빠진 것만 최대 3회 다시 만든다. 끝내 실패하면 그 심화 문제만 뺀다 (ERD-04)
8. 노트·문항·심화 문제 저장. 자료의 모든 소주제가 저장됐을 때만 시도를 완료로 기록

접수 뒤의 422·500·503은 HTTP 응답이 아니라 처리 시도의 failure_code로 남는다.

[재시도·폴백 정리 (DOC-API-004)]
| 상황                              | 이 서비스의 처리                     | 결과                                    |
| LLM 호출 실패(시간 초과·네트워크) | 첫 생성: 재시도하지 않음             | 503 → Spring이 새 시도로 최대 3회 재시도 |
| LLM JSON 형식 오류                | 1번만 다시 묻기                      | 또 틀리면 503                           |
| 일부 항목만 JSON 형식이 틀림      | 그 항목만 버림(응답 전체는 유지)     | 문항이면 재생성 대상                    |
| 일부 문항 근거 누락·형식 불량     | 그 문항만 재생성, 최대 3회           | 끝내 실패한 문항은 제외하고 저장        |
| O/X 정답이 원문과 불일치·불확정   | 그 문항만 재생성, 최대 3회           | 끝내 실패한 문항은 제외하고 저장        |
| 첫 O/X 정답 검증 LLM 호출 실패    | 재시도하지 않음                      | 503 (검증 안 된 O/X는 내보내지 않음)    |
| 재생성·재검증 중 LLM 호출 실패    | 재생성을 멈추고 통과한 문항만 사용   | 저장 (문항이 0개면 422)                 |
| 심화 문제 생성·검증 실패          | 통과한 심화 문제만 사용              | 저장 (기본 문제는 모두 유지)            |
| 원문 근거 0건                     | LLM을 부르지 않음                    | 422, Spring도 재시도하지 않음           |
| 노트 칸 0개 또는 문항 0개         | -                                    | 422 AI_INPUT_UNPROCESSABLE(근거 부족)   |
| DB 연결 끊김·시간 초과            | 재시도하지 않음                      | 503                                     |
| DB 제약 위반·데이터 형식 오류     | 재시도하지 않음                      | 500 INTERNAL_SERVER_ERROR               |
문항 재생성 3회는 한 요청 안의 한도이고, Spring의 3회 재시도는 요청 단위 한도로 따로 센다.

[SHA-256 재사용]
요청에는 파일 원본·해시가 없고 documentIds가 이미 공통 자료 번호다.
같은 파일의 결과 재사용은 Spring이 업로드 때 판단해 이 API를 호출하지 않는다.
기준은 소주제 존재 여부가 아니라 콘텐츠 생성(CONTENT_GENERATION) 단계의 완료가 반영됐는지(applied_at)다.
"""

import asyncio
from collections.abc import Sequence
from typing import Protocol

from psycopg import Error as DatabaseError
from psycopg import InterfaceError, OperationalError
from pydantic import BaseModel

from app.core.logging import logger
from app.prompts.learning.generation import (
    PROMPT_VERSION,
    RETRY_SUFFIX,
    build_advanced_prompt,
    build_generation_prompt,
    build_ox_verification_prompt,
    build_regeneration_prompt,
)
from app.repositories.learning_content_repository import LearningContentRepository
from app.repositories.learning_context_repository import (
    ConceptContext,
    ConceptPath,
    EvidenceChunk,
    LearningContextRepository,
)
from app.schemas.learning import (
    MAX_QUESTIONS_PER_KIND,
    GeneratedQuestions,
    LlmAdvancedOutput,
    LlmContentOutput,
    LlmQuestion,
    LlmRegenerationOutput,
    NoteBlock,
    NoteChapter,
    QuestionKind,
    SubtopicContent,
    SubtopicContentRequest,
)
from app.validators.learning_validator import (
    LlmOutputFormatError,
    QuestionCheck,
    ValidationContext,
    apply_ox_verdicts,
    parse_advanced_output,
    parse_content_output,
    parse_ox_verification_output,
    parse_regeneration_output,
    validate_advanced,
    validate_note,
    validate_questions,
)


# 활동 한 칸을 채우는 최소 문항 수(DOC-009 S3-1). Spring의 완료 검사와 같아야 한다.
MIN_OX = MIN_CHOICES = 3
MIN_SUBJECTIVE = 1

STORAGE_FAILED_REASON = "학습 콘텐츠 저장소 처리에 실패했습니다."
STORAGE_REJECTED_REASON = "학습 콘텐츠가 저장 규칙에 맞지 않습니다."
# 문항을 만들 원문이 0건일 때 failure_reason에 남기는 사유.
# 같은 422라도 "AI 결과가 부족함"은 다시 만들면 성공할 수 있지만, 원문 0건은 다시 해도 결과가 같다.
# Spring은 이 문구를 보고 자동 재시도를 건너뛴다. (DOC-API-004)
# 주의: backend DocumentAiFallbackService의 NO_EVIDENCE_REASON과 글자까지 같아야 한다.
NO_EVIDENCE_REASON = "문항을 만들 원문 근거가 없습니다."

# 다시 시도하면 풀릴 수 있는 저장소 장애. 연결 풀 대기 초과(PoolTimeout)와 교착도 OperationalError에 속한다.
TRANSIENT_STORAGE_ERRORS = (OperationalError, InterfaceError, OSError)


class TextGenerator(Protocol):
    """LLM 호출 인터페이스. app/clients/llm_client.py의 LlmClient가 이 형태를 따른다.

    테스트에서는 같은 메서드를 가진 가짜 객체를 넣어 실제 OpenAI 호출 없이 검증한다.
    (AI-API-002 브랜치에도 같은 인터페이스가 있다. 두 브랜치가 합쳐진 뒤 공통 위치로 옮긴다.)
    """

    async def generate(self, prompt: str) -> str: ...


class LearningContentError(Exception):
    """명세의 오류 응답 하나에 대응한다. 라우터가 { statusCode, businessCode, message }로 바꾼다."""

    def __init__(self, status_code: int, business_code: str, message: str, reason: str | None = None):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message
        # 실패 기록(failure_reason)에 남길 사유. 사용자 원문이 섞이지 않게 정해 둔 문구만 쓴다.
        self.reason = reason or message

    # 명세(AI-API-003 오류 응답 표)의 메시지를 그대로 쓴다.
    @classmethod
    def invalid_input(cls):
        return cls(400, "INVALID_INPUT", "입력값을 확인해 주세요.")

    @classmethod
    def unprocessable(cls, reason: str | None = None):
        # reason은 DB의 실패 사유로만 쓴다. 응답 코드와 메시지는 명세 그대로다.
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.", reason)

    @classmethod
    def unavailable(cls, reason: str | None = None):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.", reason)

    @classmethod
    def internal(cls, reason: str | None = None):
        return cls(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.", reason)


def limit_evidence(evidence: Sequence[EvidenceChunk], max_chars: int) -> list[EvidenceChunk]:
    """원문 순서대로 max_chars까지만 남긴다.

    소주제 하나의 근거는 보통 짧지만, 너무 길면 모델 입력 한도를 넘거나 응답이 잘린다.
    첫 조각이 max_chars보다 길어도 근거가 0개가 되지 않게 그 조각 하나는 남긴다.
    """
    kept: list[EvidenceChunk] = []
    size = 0
    for chunk in evidence:
        if kept and size + len(chunk.content) > max_chars:
            break
        kept.append(chunk)
        size += len(chunk.content)
    return kept


def _is_playable(content: SubtopicContent) -> bool:
    """한 활동이라도 한 칸을 채울 수 있으면 True.

    저장하면 재시도 때 다시 만들지 않으므로, Spring의 완료 검사를 통과하지 못할 결과는 저장하지 않는다.
    """
    questions = content.questions
    return (
        len(questions.timer_ox) >= MIN_OX
        or len(questions.multiple_choice) >= MIN_CHOICES
        or len(questions.subjective) >= MIN_SUBJECTIVE
    )


class LearningContentService:
    def __init__(
        self,
        llm: TextGenerator,
        contexts: LearningContextRepository,
        results: LearningContentRepository,
        *,
        max_questions_per_kind: int = MAX_QUESTIONS_PER_KIND,
        regeneration_rounds: int = 3,
        format_retries: int = 1,
        max_evidence_chars: int = 20_000,
        ox_verifier: TextGenerator | None = None,
        with_advanced: bool = True,
    ):
        self.llm = llm
        self.contexts = contexts
        self.results = results
        # O/X 정답 검증에 쓰는 LLM. 따로 주지 않으면 생성과 같은 클라이언트를 쓴다(테스트는 가짜를 넣는다).
        self.ox_verifier = ox_verifier or llm
        self.max_questions_per_kind = max_questions_per_kind
        # 근거 누락 문항 재생성 횟수(DOC-009의 최대 3회, DEC-AI-003).
        self.regeneration_rounds = regeneration_rounds
        # 형식 오류 시 추가로 다시 묻는 횟수. 너무 늘리면 Spring 재시도와 겹쳐 비용만 커진다.
        self.format_retries = format_retries
        self.max_evidence_chars = max_evidence_chars
        # False면 심화 문제 없이 기본 문제만 만든다.
        self.with_advanced = with_advanced

    async def validate_request(self, request: SubtopicContentRequest, source_attempt_id: str) -> SubtopicContentRequest:
        """접수 전 검사. 통과하면 근거 자료를 소주제의 자료로 좁힌 요청을 돌려준다."""
        try:
            source_id = await self.results.find_source_id(
                int(request.subtopic_id), int(source_attempt_id), request.concept_refs
            )
        except Exception as error:
            logger.exception("접수 전 조회 실패 subtopicId=%s", request.subtopic_id)
            raise LearningContentError.unavailable() from error
        if source_id is None or str(source_id) not in request.document_ids:
            raise LearningContentError.invalid_input()
        # 노트와 문항에는 소주제와 같은 자료의 근거만 연결할 수 있다. (ERD 24·34)
        return request.model_copy(update={"document_ids": [str(source_id)]})

    async def create_content(self, request: SubtopicContentRequest, source_attempt_id: str) -> bool:
        """콘텐츠를 만들어 저장한다. 이번 저장으로 자료 전체가 끝났으면 True."""
        subtopic_id, attempt_id = int(request.subtopic_id), int(source_attempt_id)
        try:
            prepared = await self.results.is_prepared(subtopic_id)
        except (DatabaseError, OSError) as error:
            raise self._storage_error("소주제 준비 상태 조회", request.subtopic_id, error) from error

        content = None if prepared else await self.generate(request, source_attempt_id)
        if content is not None and not _is_playable(content):
            raise LearningContentError.unprocessable()

        try:
            return await self.results.save_content(subtopic_id, attempt_id, content)
        except (DatabaseError, OSError) as error:
            raise self._storage_error("학습 콘텐츠 저장", request.subtopic_id, error) from error

    @staticmethod
    def _storage_error(action: str, subtopic_id: str, error: DatabaseError | OSError) -> LearningContentError:
        """일시 장애는 503, 다시 시도해도 실패할 제약 위반·데이터 오류는 500으로 나눈다."""
        # 제약 위반 메시지에는 저장하려던 문항 내용이 들어 있어, 오류 종류와 제약 이름만 남긴다.
        constraint = error.diag.constraint_name if isinstance(error, DatabaseError) else None
        logger.error("%s 실패 subtopicId=%s error=%s constraint=%s",
                     action, subtopic_id, type(error).__name__, constraint)
        if isinstance(error, TRANSIENT_STORAGE_ERRORS):
            return LearningContentError.unavailable(STORAGE_FAILED_REASON)
        return LearningContentError.internal(STORAGE_REJECTED_REASON)

    async def generate(self, request: SubtopicContentRequest, source_attempt_id: str) -> SubtopicContent:
        # ---------- 1) 근거 원문·개념 정보 조회 ----------
        try:
            evidence = await self.contexts.find_evidence(request.document_ids, request.concept_refs)
            concepts = await self.contexts.find_concepts(request.document_ids, request.concept_refs)
        except Exception as error:
            # DB 연결 실패 등. 원인은 로그로 남기고 응답은 명세의 503으로 통일한다.
            logger.exception("학습 콘텐츠 근거 조회 실패 subtopicId=%s", request.subtopic_id)
            raise LearningContentError.unavailable() from error
        # 저장소가 실수로 허용 밖 자료를 돌려줘도 여기서 한 번 더 막는다(AGENTS.md: 허용 범위 유지).
        allowed = set(request.document_ids)
        evidence = [c for c in evidence if c.document_id in allowed and c.content.strip()]
        if not evidence:
            # 원문이 0건이면 LLM을 부르지 않고 끝낸다. 재시도해도 같으므로 전용 사유를 남긴다.
            raise LearningContentError.unprocessable(NO_EVIDENCE_REASON)
        evidence = limit_evidence(evidence, self.max_evidence_chars)
        context = ValidationContext.build(evidence, request.concept_refs)

        # ---------- 2) 첫 생성 ----------
        prompt = build_generation_prompt(concepts, request.concept_refs, evidence, self.max_questions_per_kind)
        output: LlmContentOutput = await self._ask(prompt, parse_content_output)

        # ---------- 3) 노트 칸 검증 ----------
        blocks = validate_note(output.note_blocks, context)
        if not blocks:
            raise LearningContentError.unprocessable()
        context = context.with_blocks(blocks)

        # ---------- 4) 문항 검증 + 재생성 ----------
        questions: dict[QuestionKind, list[BaseModel]] = {}
        stats: dict[str, int] = {}
        for kind in QuestionKind:
            # 첫 검증의 O/X 판정 호출이 실패하면 503으로 올린다(검증 안 된 O/X를 내보내지 않는다).
            check = await self._validate(kind, output.questions_of(kind), context)
            valid = check.valid
            # 다시 만들 수: 버려진 문항 수. 단, 이미 최대 개수를 채웠으면 만들지 않는다.
            need = min(check.regenerate_count, self.max_questions_per_kind - len(valid))
            reasons = [reason_text for reason, reason_text in check.rejected if reason.regenerate]
            regenerated, failed = await self._regenerate(
                kind, need, reasons, valid, blocks, concepts, request.concept_refs, evidence, context
            )
            valid += regenerated
            # ---------- 5) 유형별 최대 개수 ----------
            questions[kind] = valid[: self.max_questions_per_kind]
            stats[kind.value] = len(questions[kind])
            stats[f"{kind.value}_dropped"] = failed + check.regenerate_count - need

        if not any(questions.values()):
            raise LearningContentError.unprocessable()

        content = SubtopicContent(
            subtopic_id=request.subtopic_id,
            note_chapter=NoteChapter(blocks=blocks),
            questions=GeneratedQuestions(
                timer_ox=questions[QuestionKind.TIMER_OX],
                multiple_choice=questions[QuestionKind.MULTIPLE_CHOICE],
                subjective=questions[QuestionKind.SUBJECTIVE],
            ),
        )

        # ---------- 6) 심화 문제 ----------
        # 저장하지 않을 결과(422)에는 유료 호출을 더 하지 않는다. 유형끼리는 서로 기다리지 않게 함께 부른다.
        if self.with_advanced and _is_playable(content):
            paths, evidence = await self._find_advanced_material(request, evidence)
            context = ValidationContext.build(evidence, request.concept_refs).with_blocks(blocks)
            counts = await asyncio.gather(*(
                self._add_advanced(kind, items, blocks, concepts, request.concept_refs, evidence, context, paths)
                for kind, items in questions.items()
            ))
            stats |= {f"{kind.value}_advanced": count for kind, count in zip(questions, counts, strict=True)}

        # 사용자 원문·문항 내용은 남기지 않고 개수만 기록한다.
        logger.info(
            "학습 콘텐츠 생성 완료 subtopicId=%s attempt=%s prompt=%s blocks=%d stats=%s",
            request.subtopic_id, source_attempt_id, PROMPT_VERSION, len(blocks), stats,
        )
        return content

    async def _validate(
        self,
        kind: QuestionKind,
        items: Sequence[LlmQuestion],
        context: ValidationContext,
        existing: Sequence[BaseModel] = (),
    ) -> QuestionCheck:
        """문항을 항목 단위로 검증한다. O/X는 통과한 문항의 정답을 근거 원문과 한 번 더 대조한다.

        O/X 판정 LLM이 응답하지 않으면 LearningContentError(503)를 올린다. 처리 여부는 호출한 쪽이 정한다.
        """
        check = validate_questions(kind, items, context, existing)
        if kind is QuestionKind.TIMER_OX and check.valid:
            await self._verify_ox_answers(check, context)
        return check

    async def _verify_ox_answers(self, check: QuestionCheck, context: ValidationContext) -> None:
        """O/X 문장과 그 근거 원문을 LLM에 보내 SUPPORTED/REFUTED/UNCERTAIN 판정을 받고 정답과 대조한다.

        여러 문장을 한 번에 판정해 호출 수를 줄인다. 정답과 맞지 않거나 UNCERTAIN인 문항은 재생성 대상으로 옮긴다.
        """
        items = [
            (question.prompt, [context.evidence[source.locator_id] for source in question.sources])
            for question in check.valid
        ]
        verdicts = await self._ask(build_ox_verification_prompt(items), parse_ox_verification_output,
                                   llm=self.ox_verifier)
        apply_ox_verdicts(check, verdicts)

    async def _ask(self, prompt: str, parse, llm: TextGenerator | None = None):
        """LLM을 호출하고 파싱한다. 형식 오류면 format_retries만큼 다시 묻는다.

        LLM 호출 자체가 실패하면 여기서 재시도하지 않고 503으로 올린다(Spring 재시도, DOC-009).
        """
        llm = llm or self.llm
        for attempt in range(self.format_retries + 1):
            try:
                raw = await llm.generate(prompt if attempt == 0 else prompt + RETRY_SUFFIX)
            except Exception as error:
                logger.warning("LLM 호출 실패: %s", type(error).__name__)
                raise LearningContentError.unavailable() from error
            try:
                return parse(raw)
            except LlmOutputFormatError as error:
                logger.warning("LLM 출력 형식 오류(%d회째): %s", attempt + 1, error)
        raise LearningContentError.unavailable()

    async def _regenerate(
        self,
        kind: QuestionKind,
        need: int,
        reasons: list[str],
        valid: list[BaseModel],
        blocks: list[NoteBlock],
        concepts: Sequence[ConceptContext],
        concept_refs: Sequence[str],
        evidence: Sequence[EvidenceChunk],
        context: ValidationContext,
    ) -> tuple[list[BaseModel], int]:
        """버려진 문항만 최대 regeneration_rounds번 다시 만든다.

        돌려주는 값: (새로 통과한 문항, 끝내 만들지 못한 개수)
        """
        added: list[BaseModel] = []
        for round_no in range(1, self.regeneration_rounds + 1):
            if need <= 0:
                break
            prompt = build_regeneration_prompt(
                kind, need, reasons, blocks, [q.prompt for q in valid + added],
                concepts, concept_refs, evidence,
            )
            try:
                output: LlmRegenerationOutput = await self._ask(prompt, parse_regeneration_output)
                # 재생성한 문항도 처음과 같은 검증(O/X 정답 대조 포함)을 거친다.
                check = await self._validate(kind, output.questions, context, existing=valid + added)
            except LearningContentError:
                # 재생성·재검증 중 LLM이 응답하지 않으면 더 시도하지 않고 통과한 문항으로 진행한다(DEC-AI-003).
                logger.warning("%s 문항 재생성 중단(%d회째)", kind.value, round_no)
                break
            # 요청한 수보다 많이 만들어도 필요한 만큼만 쓴다.
            new = check.valid[:need]
            added += new
            need -= len(new)
            reasons = [text for reason, text in check.rejected if reason.regenerate] or reasons
        return added, max(need, 0)

    async def _find_advanced_material(
        self, request: SubtopicContentRequest, evidence: list[EvidenceChunk]
    ) -> tuple[list[ConceptPath], list[EvidenceChunk]]:
        """여러 단계 떨어진 개념의 경로와, 그 개념의 원문까지 더한 근거를 돌려준다. (기획서 6-2)

        조회에 실패해도 기본 문제는 저장해야 하므로 경로 없이 진행한다.
        """
        try:
            paths = await self.contexts.find_paths(request.document_ids, request.concept_refs)
            related = list(dict.fromkeys(ref for path in paths for ref in path.related_ids))
            extra = await self.contexts.find_evidence(request.document_ids, related) if related else []
        except Exception:
            logger.exception("심화 문제 개념 관계 조회 실패 subtopicId=%s", request.subtopic_id)
            return [], evidence
        known = {chunk.locator_id for chunk in evidence}
        allowed = set(request.document_ids)
        extra = [c for c in extra if c.document_id in allowed and c.content.strip() and c.locator_id not in known]
        # 소주제 근거를 앞에 두어, 길이 제한에 걸리면 추가한 근거부터 빠지게 한다.
        return paths, limit_evidence([*evidence, *extra], self.max_evidence_chars)

    async def _add_advanced(
        self,
        kind: QuestionKind,
        questions: Sequence[BaseModel],
        blocks: list[NoteBlock],
        concepts: Sequence[ConceptContext],
        concept_refs: Sequence[str],
        evidence: Sequence[EvidenceChunk],
        context: ValidationContext,
        paths: Sequence[ConceptPath],
    ) -> int:
        """기본 문제마다 심화 문제를 1개씩 만들어 advanced에 채우고, 채운 개수를 돌려준다. (ERD-04)

        처음 1번에 더해 빠진 것만 최대 regeneration_rounds번 다시 만든다. 심화 문제 때문에 기본 문제를 버리지 않는다.
        """
        missing = dict(enumerate(questions))
        advanced: list[BaseModel] = []
        reasons: list[str] = []
        for round_no in range(self.regeneration_rounds + 1):
            if not missing:
                break
            existing = [*questions, *advanced]
            prompt = build_advanced_prompt(
                kind, missing, reasons, blocks, [q.prompt for q in existing], concepts, concept_refs, evidence, paths,
            )
            try:
                output: LlmAdvancedOutput = await self._ask(prompt, parse_advanced_output)
                accepted, reasons = validate_advanced(kind, output.questions, missing, context, existing)
                if kind is QuestionKind.TIMER_OX and accepted:
                    check = QuestionCheck(valid=list(accepted.values()))
                    await self._verify_ox_answers(check, context)
                    accepted = {index: q for index, q in accepted.items() if q in check.valid}
                    reasons += [text for _, text in check.rejected]
            except LearningContentError:
                # LLM이 응답하지 않으면 더 시도하지 않고 지금까지 통과한 심화 문제만 쓴다.
                logger.warning("%s 심화 문제 생성 중단(%d회째)", kind.value, round_no + 1)
                break
            for index, question in accepted.items():
                missing.pop(index).advanced = question
                advanced.append(question)
        return len(advanced)
