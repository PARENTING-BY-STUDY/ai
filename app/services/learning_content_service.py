"""AI-API-003 · 소주제 학습 콘텐츠 생성 처리 순서

1. 근거 원문·개념 정보 조회 (지금은 메모리 구현, 이후 PostgreSQL·Neo4j)
2. LLM 1회 호출로 정리 노트 장 + 세 유형 문항 생성 (형식 오류면 1번 다시 묻기)
3. 노트 칸 검증 → 0칸이면 422
4. 문항 검증 → 근거 누락·형식 불량 문항만 유형별로 최대 3회 재생성 (DEC-AI-003)
5. 끝내 실패한 문항은 빼고, 유형별 최대 10문항으로 자른다 → 문항이 0개면 422
6. 응답

[재시도·폴백 정리 (DOC-API-004)]
| 상황                              | 이 서비스의 처리                     | 결과                                    |
| LLM 호출 실패(시간 초과·네트워크) | 첫 생성: 재시도하지 않음             | 503 → Spring이 같은 X-Source-Attempt-Id로 최대 3회 재시도 |
| LLM JSON 형식 오류                | 1번만 다시 묻기                      | 또 틀리면 503                           |
| 일부 문항 근거 누락·형식 불량     | 그 문항만 재생성, 최대 3회           | 끝내 실패한 문항은 제외하고 200         |
| 재생성 중 LLM 호출 실패           | 재생성을 멈추고 통과한 문항만 사용   | 200 (문항이 0개면 422)                  |
| 노트 칸 0개 또는 문항 0개         | -                                    | 422 AI_INPUT_UNPROCESSABLE(근거 부족)   |
문항 재생성 3회는 한 요청 안의 한도이고, Spring의 3회 재시도는 요청 단위 한도로 따로 센다.

[SHA-256 재사용]
요청에는 파일 원본·해시가 없고 documentIds가 이미 공통 자료 번호다.
같은 파일의 검증 완료 결과 재사용은 Spring이 업로드 때 판단해 이 API 호출을 건너뛰는 방식으로 본다(팀 확인 중).
"""

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel

from app.core.logging import logger
from app.prompts.learning.generation import (
    PROMPT_VERSION,
    RETRY_SUFFIX,
    build_generation_prompt,
    build_regeneration_prompt,
)
from app.repositories.learning_context_repository import (
    ConceptContext,
    EvidenceChunk,
    LearningContextRepository,
)
from app.schemas.learning import (
    MAX_QUESTIONS_PER_KIND,
    GeneratedQuestions,
    LlmContentOutput,
    LlmRegenerationOutput,
    NoteBlock,
    NoteChapter,
    QuestionKind,
    SubtopicContentRequest,
    SubtopicContentResponse,
)
from app.validators.learning_validator import (
    LlmOutputFormatError,
    ValidationContext,
    parse_content_output,
    parse_regeneration_output,
    validate_note,
    validate_questions,
)


class TextGenerator(Protocol):
    """LLM 호출 인터페이스. app/clients/llm_client.py의 LlmClient가 이 형태를 따른다.

    테스트에서는 같은 메서드를 가진 가짜 객체를 넣어 실제 OpenAI 호출 없이 검증한다.
    (AI-API-002 브랜치에도 같은 인터페이스가 있다. 두 브랜치가 합쳐진 뒤 공통 위치로 옮긴다.)
    """

    async def generate(self, prompt: str) -> str: ...


class LearningContentError(Exception):
    """명세의 오류 응답 하나에 대응한다. 라우터가 { statusCode, businessCode, message }로 바꾼다."""

    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    # 명세(AI-API-003 오류 응답 표)의 메시지를 그대로 쓴다.
    @classmethod
    def unprocessable(cls):
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.")

    @classmethod
    def unavailable(cls):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.")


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


class LearningContentService:
    def __init__(
        self,
        llm: TextGenerator,
        contexts: LearningContextRepository,
        *,
        max_questions_per_kind: int = MAX_QUESTIONS_PER_KIND,
        regeneration_rounds: int = 3,
        format_retries: int = 1,
        max_evidence_chars: int = 20_000,
    ):
        self.llm = llm
        self.contexts = contexts
        self.max_questions_per_kind = max_questions_per_kind
        # 근거 누락 문항 재생성 횟수(DOC-009의 최대 3회, DEC-AI-003).
        self.regeneration_rounds = regeneration_rounds
        # 형식 오류 시 추가로 다시 묻는 횟수. 너무 늘리면 Spring 재시도와 겹쳐 비용만 커진다.
        self.format_retries = format_retries
        self.max_evidence_chars = max_evidence_chars

    async def generate(self, request: SubtopicContentRequest, source_attempt_id: str) -> SubtopicContentResponse:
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
            raise LearningContentError.unprocessable()  # 문항을 만들 근거 부족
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
            check = validate_questions(kind, output.questions_of(kind), context)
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

        # 사용자 원문·문항 내용은 남기지 않고 개수만 기록한다.
        logger.info(
            "학습 콘텐츠 생성 완료 subtopicId=%s attempt=%s prompt=%s blocks=%d stats=%s",
            request.subtopic_id, source_attempt_id, PROMPT_VERSION, len(blocks), stats,
        )
        return SubtopicContentResponse(
            subtopic_id=request.subtopic_id,
            note_chapter=NoteChapter(blocks=blocks),
            questions=GeneratedQuestions(
                timer_ox=questions[QuestionKind.TIMER_OX],
                multiple_choice=questions[QuestionKind.MULTIPLE_CHOICE],
                subjective=questions[QuestionKind.SUBJECTIVE],
            ),
        )

    async def _ask(self, prompt: str, parse):
        """LLM을 호출하고 파싱한다. 형식 오류면 format_retries만큼 다시 묻는다.

        LLM 호출 자체가 실패하면 여기서 재시도하지 않고 503으로 올린다(Spring 재시도, DOC-009).
        """
        for attempt in range(self.format_retries + 1):
            try:
                raw = await self.llm.generate(prompt if attempt == 0 else prompt + RETRY_SUFFIX)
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
            except LearningContentError:
                # 재생성 중 LLM이 응답하지 않으면 더 시도하지 않고 통과한 문항으로 진행한다(DEC-AI-003).
                logger.warning("%s 문항 재생성 중단(%d회째)", kind.value, round_no)
                break
            check = validate_questions(kind, output.questions, context, existing=valid + added)
            # 요청한 수보다 많이 만들어도 필요한 만큼만 쓴다.
            new = check.valid[:need]
            added += new
            need -= len(new)
            reasons = [text for reason, text in check.rejected if reason.regenerate] or reasons
        return added, max(need, 0)
