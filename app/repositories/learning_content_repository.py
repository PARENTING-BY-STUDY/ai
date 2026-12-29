"""AI-API-003 · 정리 노트·문제은행 저장과 처리 결과 기록 저장소

처리 시도(source_attempt_id)는 자료 1개의 콘텐츠 생성 단계 전체를 가리키고, 이 API는 소주제마다 호출된다.
그래서 소주제 1개를 저장했다고 바로 완료로 기록하지 않고, 자료의 모든 소주제가 준비됐을 때만 완료로 기록한다.
"""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from app.repositories.source_repository import COMPLETED, FAILED, PROCESSING, AttemptMismatchError
from app.schemas.learning import (
    GeneratedQuestions,
    MultipleChoiceQuestion,
    NoteBlock,
    OxQuestion,
    SourceRef,
    SubjectiveQuestion,
    SubtopicContent,
)

# 이 저장소가 결과를 기록하는 처리 단계
CONTENT_STAGE = "CONTENT_GENERATION"


class LearningContentRepository(Protocol):
    """서비스는 이 규격에만 의존한다. 테스트에서는 메모리 구현으로 바꿔 끼운다."""

    async def find_source_id(self, subtopic_id: int, source_attempt_id: int, concept_refs: Sequence[str]) -> int | None:
        """소주제가 속한 자료 번호를 돌려준다.

        처리 중인 콘텐츠 생성 시도가 아니거나, 소주제에 등록되지 않은 개념이 있으면 None.
        """
        ...

    async def is_prepared(self, subtopic_id: int) -> bool:
        """이미 저장된 소주제면 True. 유료 생성을 다시 하지 않는다."""
        ...

    async def save_content(self, subtopic_id: int, source_attempt_id: int, content: SubtopicContent | None) -> bool:
        """콘텐츠 저장과 완료 기록을 한 트랜잭션으로 처리한다.

        - 이미 저장된 소주제면 content를 버린다. content가 None이면 완료 여부만 확인한다.
        - 이번 호출로 시도가 완료되면 True. 남은 소주제가 있으면 False.
        - 콘텐츠를 저장할 수 없는 시도면 AttemptMismatchError. 이때는 아무것도 저장하지 않는다.
        """
        ...

    async def mark_failed(self, source_attempt_id: int, failure_code: str, failure_reason: str) -> None:
        """실패를 기록한다. 처리 중인 시도가 아니면 AttemptMismatchError."""
        ...


# 주관식 추가 출제(AI-API-008)는 단계 코드를 함께 쓰지만 별도 요청이므로 제외한다.
_IS_CONTENT_ATTEMPT = """
a.source_attempt_id = %(attempt)s AND a.stage_code = 'CONTENT_GENERATION'
  AND (public.erd_metadata(a.validation_result) ->> 'purpose') IS DISTINCT FROM 'EXTRA_QUESTION'
"""

_FIND_SOURCE = f"""
SELECT t.source_id
FROM public.tbl_subtopic t
JOIN public.tbl_source_processing_attempt a ON a.source_id = t.source_id
WHERE t.subtopic_id = %(subtopic)s AND a.status_code = 'PROCESSING' AND {_IS_CONTENT_ATTEMPT}
  AND NOT EXISTS (
      SELECT 1 FROM unnest(%(concepts)s::text[]) AS wanted(concept_key)
      WHERE NOT EXISTS (
          SELECT 1 FROM public.tbl_subtopic_concept c
          WHERE c.subtopic_id = t.subtopic_id AND c.concept_key = wanted.concept_key
      )
  )
"""

_IS_PREPARED = "SELECT note_prepared_at IS NOT NULL FROM public.tbl_subtopic WHERE subtopic_id = %s"

# 자료 행을 잠가 같은 자료의 소주제 저장을 한 번에 하나씩 처리한다. Spring의 결과 반영도 같은 순서로 잠근다.
# 다른 소주제가 먼저 실패해 FAILED가 됐어도, 이미 만든 콘텐츠는 저장해 재시도 때 다시 만들지 않는다.
# Spring이 실패를 이미 반영했어도(applied_at) 늦게 끝난 소주제의 결과는 저장한다. (DOC-API-004)
# 실패는 바로 반영되므로, 이때 결과를 버리면 정상으로 만든 소주제까지 재시도에서 다시 만들게 된다.
# 늦게 저장해도 안전한 이유:
#   - 완료(COMPLETED)된 시도는 상태 조건에서 걸러져 저장할 수 없다.
#   - 이미 준비된 소주제는 덮어쓰지 않으므로 완료된 자료의 내용은 바뀌지 않는다. (save_content)
#   - 끝난 시도의 상태는 바꾸지 않는다. 완료는 진행 중인 재시도만 기록한다. (save_content)
#   - 옛 시도와 재시도가 겹쳐도 자료 행을 먼저 잠그므로 한 번에 하나씩 저장한다.
_LOCK_ATTEMPT = f"""
SELECT s.source_id, a.status_code
FROM public.tbl_source s
JOIN public.tbl_source_processing_attempt a ON a.source_id = s.source_id
WHERE a.status_code IN ('PROCESSING', 'FAILED') AND {_IS_CONTENT_ATTEMPT}
FOR NO KEY UPDATE OF s, a
"""

_LOCK_SUBTOPIC = """
SELECT note_prepared_at IS NOT NULL
FROM public.tbl_subtopic
WHERE subtopic_id = %s AND source_id = %s
FOR NO KEY UPDATE
"""

_INSERT_BLOCK = """
INSERT INTO public.tbl_note_block (subtopic_id, block_no, block_type, render_payload)
VALUES (%s, %s, %s, %s)
RETURNING block_id
"""

# 발췌문은 모델이 옮겨 쓴 문장이 아니라 저장된 원문을 그대로 쓴다.
_INSERT_BLOCK_EVIDENCE = """
INSERT INTO public.tbl_note_block_evidence (block_id, locator_id, evidence_excerpt)
SELECT %s, c.locator_id, string_agg(c.chunk_text, E'\\n' ORDER BY c.chunk_id)
FROM public.tbl_source_chunk c
WHERE c.locator_id = ANY(%s::bigint[])
GROUP BY c.locator_id
"""

_INSERT_QUESTION = """
INSERT INTO public.tbl_question
    (subtopic_id, concept_keys, question_kind, prompt, hint_block_id,
     truth_answer, subjective_kind, model_answer, grading_criteria, keywords, base_question_id)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
RETURNING question_id
"""

_INSERT_OPTION = """
INSERT INTO public.tbl_question_option (question_id, option_no, option_text, is_correct)
VALUES (%s, %s, %s, %s)
"""

_INSERT_QUESTION_EVIDENCE = """
INSERT INTO public.tbl_question_evidence (question_id, locator_id)
SELECT %s, unnest(%s::bigint[])
"""

_MARK_PREPARED = "UPDATE public.tbl_subtopic SET note_prepared_at = CURRENT_TIMESTAMP WHERE subtopic_id = %s"

_HAS_UNPREPARED = """
SELECT EXISTS (SELECT 1 FROM public.tbl_subtopic WHERE source_id = %s AND note_prepared_at IS NULL)
"""

_FINISH_ATTEMPT = f"""
UPDATE public.tbl_source_processing_attempt a
SET status_code = %(status)s, failure_code = %(code)s, failure_reason = %(reason)s,
    finished_at = CURRENT_TIMESTAMP
WHERE a.status_code = 'PROCESSING' AND {_IS_CONTENT_ATTEMPT}
"""


def _locator_ids(sources: Sequence[SourceRef]) -> list[int]:
    return list(dict.fromkeys(int(source.locator_id) for source in sources))


class DbLearningContentRepository:
    """PostgreSQL 구현. 값은 모두 매개변수로 넘긴다."""

    def __init__(self, connection: Callable[[], AbstractAsyncContextManager[AsyncConnection]]):
        self._connection = connection

    async def find_source_id(self, subtopic_id: int, source_attempt_id: int, concept_refs: Sequence[str]) -> int | None:
        async with self._connection() as conn:
            cursor = await conn.execute(
                _FIND_SOURCE,
                {"subtopic": subtopic_id, "attempt": source_attempt_id, "concepts": list(concept_refs)},
            )
            row = await cursor.fetchone()
            return row[0] if row else None

    async def is_prepared(self, subtopic_id: int) -> bool:
        async with self._connection() as conn:
            row = await (await conn.execute(_IS_PREPARED, (subtopic_id,))).fetchone()
            return bool(row and row[0])

    async def save_content(self, subtopic_id: int, source_attempt_id: int, content: SubtopicContent | None) -> bool:
        async with self._connection() as conn, conn.transaction():
            attempt = await (await conn.execute(_LOCK_ATTEMPT, {"attempt": source_attempt_id})).fetchone()
            if attempt is None:
                raise AttemptMismatchError("콘텐츠를 저장할 수 있는 시도를 찾을 수 없습니다.")
            source_id, status = attempt
            subtopic = await (await conn.execute(_LOCK_SUBTOPIC, (subtopic_id, source_id))).fetchone()
            if subtopic is None:
                raise AttemptMismatchError("시도한 자료의 소주제가 아닙니다.")
            # 같은 요청이 겹쳐 먼저 저장한 결과가 있으면 그대로 두고 완료 여부만 확인한다.
            if content is not None and not subtopic[0]:
                blocks = await self._insert_note(conn, subtopic_id, content.note_chapter.blocks)
                await self._insert_questions(conn, subtopic_id, content.questions, blocks)
                await conn.execute(_MARK_PREPARED, (subtopic_id,))
            # 이미 실패로 끝난 시도다. 콘텐츠만 남기고, 완료 여부는 다음 재시도가 확인한다.
            if status != PROCESSING:
                return False
            (remaining,) = await (await conn.execute(_HAS_UNPREPARED, (source_id,))).fetchone()
            if remaining:
                return False
            await self._finish(conn, source_attempt_id, COMPLETED)
            return True

    async def mark_failed(self, source_attempt_id: int, failure_code: str, failure_reason: str) -> None:
        async with self._connection() as conn, conn.transaction():
            await self._finish(conn, source_attempt_id, FAILED, failure_code, failure_reason)

    async def _finish(self, conn, source_attempt_id, status, code=None, reason=None) -> None:
        cursor = await conn.execute(
            _FINISH_ATTEMPT, {"attempt": source_attempt_id, "status": status, "code": code, "reason": reason}
        )
        if cursor.rowcount == 0:
            raise AttemptMismatchError("처리 중인 콘텐츠 생성 시도를 찾을 수 없습니다.")

    async def _insert_note(self, conn, subtopic_id: int, blocks: Sequence[NoteBlock]) -> dict[str, int]:
        """노트 칸을 저장하고 { 응답 내 식별자(blockRef): 저장된 block_id }를 돌려준다."""
        saved = {}
        for no, block in enumerate(blocks, start=1):
            cursor = await conn.execute(
                _INSERT_BLOCK, (subtopic_id, no, block.type.value, Jsonb({"content": block.content}))
            )
            (block_id,) = await cursor.fetchone()
            saved[block.block_ref] = block_id
            await conn.execute(_INSERT_BLOCK_EVIDENCE, (block_id, _locator_ids(block.sources)))
        return saved

    async def _insert_questions(
        self, conn, subtopic_id: int, questions: GeneratedQuestions, blocks: dict[str, int]
    ) -> None:
        for question in (*questions.timer_ox, *questions.multiple_choice, *questions.subjective):
            question_id = await self._insert_question(conn, subtopic_id, question, blocks)
            if question.advanced is not None:
                # 심화 문제는 원문항 번호를 base_question_id로 남긴다. (ERD-04)
                await self._insert_question(conn, subtopic_id, question.advanced, blocks, question_id)

    async def _insert_question(
        self,
        conn,
        subtopic_id: int,
        question: OxQuestion | MultipleChoiceQuestion | SubjectiveQuestion,
        blocks: dict[str, int],
        base_question_id: int | None = None,
    ) -> int:
        # 유형 코드는 API 명세와 ERD 32의 이름이 달라 저장할 때 바꾼다.
        truth, subjective, options = None, (None, None, None, None), []
        if isinstance(question, OxQuestion):
            kind, truth = "TIMED_OX", question.answer
        elif isinstance(question, MultipleChoiceQuestion):
            kind, options = "MULTIPLE_CHOICE", question.options
        else:
            kind, grading = "WRITTEN_ANSWER", question.grading_data
            subjective = (question.type.value, grading.reference_answer, grading.grading_criteria, grading.keywords)
        cursor = await conn.execute(_INSERT_QUESTION, (
            subtopic_id, question.concept_refs, kind, question.prompt, blocks[question.note_block_ref],
            truth, *subjective, base_question_id,
        ))
        (question_id,) = await cursor.fetchone()
        for no, option in enumerate(options, start=1):
            await conn.execute(_INSERT_OPTION, (question_id, no, option.text, option.is_correct))
        await conn.execute(_INSERT_QUESTION_EVIDENCE, (question_id, _locator_ids(question.sources)))
        return question_id


class InMemoryLearningContentRepository:
    """테스트용 저장소. 시도 1개와 그 자료의 소주제만 다루며 규칙은 DB 구현과 같다."""

    def __init__(
        self, subtopics: Sequence[int] = (1,), concepts: Sequence[str] = ("concept-1",),
        source_id: int = 50, attempt_id: int = 101, status: str = PROCESSING,
    ):
        self.source_id, self.attempt_id, self.status = source_id, attempt_id, status
        self.concepts = set(concepts)
        self.failure: tuple[str, str] | None = None
        # 재시도가 시작되기 전에 실패로 끝난 옛 시도 번호. 늦게 끝난 작업이 이 번호로 저장하러 온다.
        self.failed_attempts: set[int] = set()
        # { subtopic_id: 저장된 콘텐츠 }. 아직 준비되지 않은 소주제는 None.
        self.contents: dict[int, SubtopicContent | None] = dict.fromkeys(subtopics)

    def start_retry(self, attempt_id: int) -> None:
        """실패한 현재 시도를 옛 시도로 남기고 새 시도를 시작한다. 실제로는 Spring이 하는 일이다."""
        self.failed_attempts.add(self.attempt_id)
        self.attempt_id, self.status = attempt_id, PROCESSING

    async def find_source_id(self, subtopic_id: int, source_attempt_id: int, concept_refs: Sequence[str]) -> int | None:
        found = (
            subtopic_id in self.contents and source_attempt_id == self.attempt_id
            and self.status == PROCESSING and self.concepts.issuperset(concept_refs)
        )
        return self.source_id if found else None

    async def is_prepared(self, subtopic_id: int) -> bool:
        return self.contents.get(subtopic_id) is not None

    async def save_content(self, subtopic_id: int, source_attempt_id: int, content: SubtopicContent | None) -> bool:
        # 실패로 끝난 옛 시도도 저장은 할 수 있다. 완료된 시도와 모르는 시도는 막는다.
        late = source_attempt_id in self.failed_attempts
        current = source_attempt_id == self.attempt_id and self.status in (PROCESSING, FAILED)
        if not (late or current) or subtopic_id not in self.contents:
            raise AttemptMismatchError("콘텐츠를 저장할 수 있는 시도를 찾을 수 없습니다.")
        if self.contents[subtopic_id] is None:
            self.contents[subtopic_id] = content
        # 옛 시도는 콘텐츠만 남긴다. 완료는 진행 중인 시도만 기록한다.
        if late or self.status != PROCESSING or None in self.contents.values():
            return False
        self.status = COMPLETED
        return True

    async def mark_failed(self, source_attempt_id: int, failure_code: str, failure_reason: str) -> None:
        if source_attempt_id != self.attempt_id or self.status != PROCESSING:
            raise AttemptMismatchError("처리 중인 콘텐츠 생성 시도를 찾을 수 없습니다.")
        self.status, self.failure = FAILED, (failure_code, failure_reason)
