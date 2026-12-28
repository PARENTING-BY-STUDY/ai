"""AI-API-008 · 주관식 추가 문항 생성 처리 순서

1. 자료·소주제·개념이 이어져 있는지 확인하고 노트 칸과 이미 있는 문항을 읽는다. 이어져 있지 않으면 400
2. 개념의 근거 원문과 이어진 노트 칸만 남긴다. 하나도 없으면 422. 원문이 길면 노트 칸과 이어진 근거부터 담는다.
3. LLM을 1번 불러 요청한 유형의 문항 1개를 만든다. 응답이 없으면 503
4. 유형, 필수 값, 노트 칸, 근거, 기존 문항과의 중복을 검증한다. 통과하지 못하면 503

[중복을 막는 방법과 한계]
- 이미 있는 문항을 LLM에 보여 주어 다른 내용을 묻게 하고, 그래도 같은 문장이 나오면 버린다.
- 문장은 공백, 문장부호, 대소문자 차이를 없애고 비교한다. 표현이 다르고 뜻만 같은 문항까지 모두 걸러 내지는 못한다.
- 아직 DB에 저장되지 않은 문항은 알 수 없다. 만든 문항은 Spring이 저장한 뒤부터 비교 대상이 된다.

[오류를 나누는 기준]
- 422: 재료가 부족하다. 다시 요청해도 결과가 같다.
- 503: 이번 응답을 쓸 수 없다. 다시 요청하면 성공할 수 있다.
- LLM이 {"questions": []}라고 분명히 답한 때만 자료 부족(422)이다. questions가 없거나 목록이 아니면 잘못된 응답(503)이다.

여기서는 LLM을 다시 부르지 않는다. 실패한 유형만 최대 3회 다시 요청하는 일은 Spring이 맡으므로,
양쪽에서 재시도하면 유료 호출이 곱으로 늘어난다. (DEC-AI-016)
중복 요청 방지와 결과 저장도 Spring이 맡는다.
"""

from collections.abc import Sequence

from pydantic import ValidationError

from app.core.logging import logger
from app.prompts.learning.subjective_question import PROMPT_VERSION, build_subjective_question_prompt
from app.repositories.learning_context_repository import EvidenceChunk, LearningContextRepository
from app.repositories.subjective_question_repository import (
    StoredNoteBlock,
    StoredQuestion,
    SubjectiveQuestionRepository,
)
from app.schemas.learning import LlmQuestion, LlmRegenerationOutput, QuestionKind, SubjectiveQuestion
from app.schemas.subjective_question import (
    SubjectiveQuestionGenerationRequest,
    SubjectiveQuestionGenerationResponse,
)
from app.services.learning_content_service import LearningContentError, TextGenerator, limit_evidence
from app.validators.learning_validator import (
    LlmOutputFormatError,
    ValidationContext,
    _load_json,
    validate_questions,
)


class SubjectiveQuestionService:
    def __init__(
        self,
        llm: TextGenerator,
        contexts: LearningContextRepository,
        notes: SubjectiveQuestionRepository,
        *,
        max_evidence_chars: int = 20_000,
    ):
        self.llm = llm
        self.contexts = contexts  # 근거 원문과 개념 정보
        self.notes = notes  # 저장된 노트 칸
        self.max_evidence_chars = max_evidence_chars

    async def generate(self, request: SubjectiveQuestionGenerationRequest) -> SubjectiveQuestionGenerationResponse:
        documents, concept_refs = [request.document_id], [request.concept_id]

        # ---------- 1) 연결 확인과 재료 조회 ----------
        try:
            blocks = await self.notes.find_note_blocks(request.document_id, request.subtopic_id, request.concept_id)
            if blocks is None:
                # 존재하지 않거나 서로 이어지지 않은 번호다. AI-API-003과 같이 입력 오류로 알린다.
                raise LearningContentError.invalid_input()
            existing = await self.notes.find_existing_questions(
                request.subtopic_id, request.concept_id, request.type
            )
            evidence = await self.contexts.find_evidence(documents, concept_refs)
            concepts = await self.contexts.find_concepts(documents, concept_refs)
        except LearningContentError:
            raise
        except Exception as error:
            # DB 연결 실패 등. 자세한 원인은 로그에만 남긴다.
            logger.exception("주관식 추가 문항 재료 조회 실패 subtopicId=%s", request.subtopic_id)
            raise LearningContentError.unavailable() from error

        # ---------- 2) 쓸 수 있는 근거와 노트 칸만 남기기 ----------
        # 저장소가 실수로 다른 자료를 돌려줘도 여기서 한 번 더 막는다.
        evidence = [c for c in evidence if c.document_id == request.document_id and c.content.strip()]
        evidence = self._limit_with_linked_first(evidence, blocks)
        context = ValidationContext.build(evidence, concept_refs)
        # 소주제에는 다른 개념의 칸도 있다. LLM에 보여 줄 근거와 겹치는 칸만 문항과 연결할 수 있다.
        usable = {b.block_id: b for b in blocks if b.locator_ids & context.evidence.keys()}
        if not usable:
            raise LearningContentError.unprocessable()  # 근거가 없거나, 근거와 이어진 노트 칸이 없음

        # ---------- 3) LLM 1회 호출 ----------
        prompt = build_subjective_question_prompt(
            request.type, request.concept_id, concepts, list(usable.values()), evidence,
            [question.prompt for question in existing],
        )
        try:
            raw = await self.llm.generate(prompt)
        except Exception as error:
            # 오류 메시지에 프롬프트(사용자 자료)가 섞일 수 있어 종류만 남긴다.
            logger.warning("주관식 추가 문항 LLM 호출 실패: %s", type(error).__name__)
            raise LearningContentError.unavailable() from error
        try:
            items = self._parse_questions(raw)
        except LlmOutputFormatError as error:
            logger.warning("주관식 추가 문항 LLM 출력 형식 오류: %s", error)
            raise LearningContentError.unavailable() from error
        if not items:
            # 프롬프트에서 "만들 수 없으면 빈 목록"으로 답하게 했다. 예: 비교할 다른 개념이 자료에 없음
            raise LearningContentError.unprocessable()

        # ---------- 4) 검증 ----------
        response = self._pick_valid(request, items, context, usable, existing)
        logger.info(
            "주관식 추가 문항 생성 완료 subtopicId=%s type=%s prompt=%s",
            request.subtopic_id, request.type.value, PROMPT_VERSION,
        )
        return response

    def _limit_with_linked_first(
        self, evidence: Sequence[EvidenceChunk], blocks: Sequence[StoredNoteBlock]
    ) -> list[EvidenceChunk]:
        """길이 제한 안에 들어갈 근거를 고른다. 노트 칸과 이어진 근거를 먼저 담는다.

        앞에서부터 자르면, 노트 칸의 근거가 자료 뒤쪽에만 있을 때 근거가 있는데도 근거 부족(422)이 된다.
        남은 자리에는 같은 개념의 다른 근거를 담고, 마지막에 원문 순서로 되돌려 LLM이 흐름대로 읽게 한다.
        """
        linked_ids = frozenset().union(*(block.locator_ids for block in blocks))
        # False가 True보다 앞이므로 이어진 근거가 먼저 온다. sorted는 같은 묶음 안의 원래 순서를 지킨다.
        order = sorted(evidence, key=lambda chunk: chunk.locator_id not in linked_ids)
        kept = {chunk.locator_id for chunk in limit_evidence(order, self.max_evidence_chars)}
        return [chunk for chunk in evidence if chunk.locator_id in kept]

    @staticmethod
    def _parse_questions(raw: str) -> list[LlmQuestion]:
        """LLM 답에서 문항 목록을 꺼낸다. 빈 목록은 LLM이 자료 부족을 분명히 알린 경우에만 나온다.

        공통 출력 모델은 questions가 없거나 null이어도 빈 목록으로 바꾼다. 그대로 쓰면 잘못된 응답을 자료 부족으로
        잘못 알리게 되므로, 이 API에서는 목록이 실제로 있는지 먼저 확인한다.
        이미 변환한 data를 모델에 바로 넣는다. 공통 파서에 raw를 다시 넘기면 같은 JSON을 두 번 읽게 된다.
        """
        data = _load_json(raw)  # JSON이 아니면 LlmOutputFormatError
        if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
            raise LlmOutputFormatError("questions 목록이 없습니다.")
        try:
            return LlmRegenerationOutput.model_validate(data).questions
        except ValidationError as error:
            # 공통 파서와 같은 규칙: 원문은 사용자 자료가 섞일 수 있어 개수만 남기고, 형식 오류(503)로 알린다.
            raise LlmOutputFormatError(f"형식 오류 {error.error_count()}건") from error

    @staticmethod
    def _pick_valid(
        request: SubjectiveQuestionGenerationRequest,
        items: Sequence[LlmQuestion],
        context: ValidationContext,
        blocks: dict[str, StoredNoteBlock],
        existing: Sequence[StoredQuestion],
    ) -> SubjectiveQuestionGenerationResponse:
        """검증을 통과한 첫 문항을 응답으로 만들어 돌려준다. LLM이 여러 개를 만들어도 응답은 1개다."""
        # AI-API-003과 같은 검사: 필수 값, 길이, 개념, 노트 칸 존재, 자료에 실제로 있는 근거, 기존 문항과 중복
        context = ValidationContext(context.evidence, context.concept_refs, frozenset(blocks))
        check = validate_questions(QuestionKind.SUBJECTIVE, items, context, existing)
        reasons = [text for _, text in check.rejected]
        for question in check.valid:
            # 이 API에서만 필요한 검사 두 가지
            if question.type is not request.type:
                reasons.append("요청한 유형이 아닙니다.")
            elif not blocks[question.note_block_ref].locator_ids & {s.locator_id for s in question.sources}:
                # 문항과 노트 칸이 서로 다른 내용을 다루면 힌트로 쓸 수 없다.
                reasons.append("문항의 근거와 노트 칸의 근거가 이어지지 않습니다.")
            else:
                try:
                    return SubjectiveQuestionService._to_response(question)
                except ValidationError:
                    # 응답 모델의 필수 값 규칙을 어긴 문항이다. 서버 오류(500)로 만들지 않고 다음 문항을 본다.
                    reasons.append("응답 필수 값이 비어 있습니다.")
        # 사유는 정해 둔 문구라 사용자 자료가 섞이지 않는다.
        logger.warning("주관식 추가 문항 검증 실패 subtopicId=%s reasons=%s", request.subtopic_id, reasons)
        raise LearningContentError.unavailable()

    @staticmethod
    def _to_response(question: SubjectiveQuestion) -> SubjectiveQuestionGenerationResponse:
        """공통 문항 모델을 이 API의 응답 모양으로 옮긴다. 필수 값이 비어 있으면 ValidationError가 난다."""
        return SubjectiveQuestionGenerationResponse(
            type=question.type,
            question=question.prompt,
            reference_answer=question.grading_data.reference_answer,
            grading_criteria=question.grading_data.grading_criteria,
            keywords=question.grading_data.keywords,
            note_block_ref=question.note_block_ref,
            sources=question.sources,
        )
