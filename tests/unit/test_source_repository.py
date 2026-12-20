"""AI-API-001 · 원문 저장소 단위 테스트 (메모리 구현, DB 없음)"""

import asyncio

import pytest

from app.loaders.source_text import NO_TEXT_MESSAGE, SourceLocator, SourceText
from app.repositories.source_repository import (
    COMPLETED,
    FAILED,
    PROCESSING,
    AttemptMismatchError,
    InMemorySourceRepository,
    ProcessingAttempt,
)

SOURCE_ID = 50
ATTEMPT_ID = 101


def page(page_no: int, text: str) -> SourceText:
    """테스트용 쪽 텍스트를 만든다."""
    return SourceText(text=text, locator=SourceLocator(page_no=page_no))


def repo_with(attempt: ProcessingAttempt | None = None) -> InMemorySourceRepository:
    """자료 50(PDF)과 시도 101을 넣어 둔 저장소. 기본은 처리 중인 INDEXING 시도."""
    return InMemorySourceRepository(
        file_formats={SOURCE_ID: "PDF"},
        attempts={ATTEMPT_ID: attempt or ProcessingAttempt(source_id=SOURCE_ID)},
    )


def _run(coro):
    return asyncio.run(coro)


# ---------- 정상 (5개) ----------

def test_save_chunks_in_order_and_complete():
    # 정상 1: 청크를 원문 순서대로 저장하고, 시도를 COMPLETED로 기록한다.
    repo = repo_with()
    assert _run(repo.has_chunks(SOURCE_ID)) is False

    _run(repo.save_chunks(SOURCE_ID, ATTEMPT_ID, [page(1, "고려"), page(3, "조선")], [[0.1], [0.2]]))

    assert repo.chunks[SOURCE_ID] == [(page(1, "고려"), [0.1]), (page(3, "조선"), [0.2])]
    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert _run(repo.has_chunks(SOURCE_ID)) is True


def test_find_file_format():
    # 정상 2: 자료 형식을 돌려주고, 없는 자료는 None이다.
    repo = repo_with()
    assert _run(repo.find_file_format(SOURCE_ID)) == "PDF"
    assert _run(repo.find_file_format(999)) is None


def test_mark_completed_without_chunks():
    # 정상 3: 건너뛸 때는 청크 없이 COMPLETED만 기록한다.
    repo = repo_with()
    _run(repo.mark_completed(SOURCE_ID, ATTEMPT_ID))
    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert _run(repo.has_chunks(SOURCE_ID)) is False


def test_mark_failed_with_code_and_reason():
    # 정상 4: 실패 코드와 사유를 함께 기록한다.
    repo = repo_with()
    _run(repo.mark_failed(SOURCE_ID, ATTEMPT_ID, "AI_INPUT_UNPROCESSABLE", NO_TEXT_MESSAGE))
    attempt = repo.attempts[ATTEMPT_ID]
    assert (attempt.status_code, attempt.failure_code, attempt.failure_reason) == (
        FAILED, "AI_INPUT_UNPROCESSABLE", NO_TEXT_MESSAGE
    )


def test_has_processing_attempt_until_finished():
    # 정상 5: 처리 중이면 True, 결과를 기록한 뒤에는 False다.
    repo = repo_with()
    assert _run(repo.has_processing_attempt(SOURCE_ID, ATTEMPT_ID)) is True

    _run(repo.mark_completed(SOURCE_ID, ATTEMPT_ID))

    assert _run(repo.has_processing_attempt(SOURCE_ID, ATTEMPT_ID)) is False


# ---------- 막힘 (3개) ----------

@pytest.mark.parametrize(
    ("attempt", "attempt_id"),
    [
        (ProcessingAttempt(source_id=51), ATTEMPT_ID),
        (ProcessingAttempt(source_id=SOURCE_ID, stage_code="CONCEPT_EXTRACTION"), ATTEMPT_ID),
        (ProcessingAttempt(source_id=SOURCE_ID, status_code=COMPLETED), ATTEMPT_ID),
        (ProcessingAttempt(source_id=SOURCE_ID), 999),
    ],
    # 다른 자료의 시도 / 다른 단계 / 이미 끝난 시도 / 없는 시도
    ids=["other-source", "other-stage", "finished", "missing"],
)
def test_reject_when_not_my_processing_attempt(attempt, attempt_id):
    # 막힘 1: 처리 중인 내 INDEXING 시도가 아니면 청크를 하나도 넣지 않고, 시도 행도 그대로 둔다.
    repo = repo_with(attempt)
    status_before = attempt.status_code
    # 접수 전 확인도 같은 조건으로 거른다.
    assert _run(repo.has_processing_attempt(SOURCE_ID, attempt_id)) is False

    with pytest.raises(AttemptMismatchError):
        _run(repo.save_chunks(SOURCE_ID, attempt_id, [page(1, "고려")], [[0.1]]))

    assert SOURCE_ID not in repo.chunks
    assert attempt.status_code == status_before


def test_not_overwrite_finished_attempt():
    # 막힘 2: 완료된 시도는 실패로 덮어쓰지 않는다.
    repo = repo_with()
    _run(repo.mark_completed(SOURCE_ID, ATTEMPT_ID))

    with pytest.raises(AttemptMismatchError):
        _run(repo.mark_failed(SOURCE_ID, ATTEMPT_ID, "AI_INPUT_UNPROCESSABLE", NO_TEXT_MESSAGE))

    attempt = repo.attempts[ATTEMPT_ID]
    assert (attempt.status_code, attempt.failure_code) == (COMPLETED, None)


def test_reject_when_chunk_and_vector_counts_differ():
    # 막힘 3: 청크와 벡터 개수가 다르면 아무것도 저장하지 않는다.
    repo = repo_with()

    with pytest.raises(ValueError):
        _run(repo.save_chunks(SOURCE_ID, ATTEMPT_ID, [page(1, "고려"), page(3, "조선")], [[0.1]]))

    assert SOURCE_ID not in repo.chunks
    assert repo.attempts[ATTEMPT_ID].status_code == PROCESSING