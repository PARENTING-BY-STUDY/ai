"""AI-API-001 · 원문 분할 및 임베딩 백그라운드 실행 단위 테스트 (DB·콜백 호출 없음)"""

import asyncio

import pytest

from app.repositories.source_repository import (
    COMPLETED,
    FAILED,
    PROCESSING,
    AttemptMismatchError,
    InMemorySourceRepository,
    ProcessingAttempt,
)
from app.services.document_indexing_service import DocumentIndexingError
from app.workers.document_indexing_worker import (
    INTERNAL_ERROR_CODE,
    INTERNAL_ERROR_REASON,
    DocumentIndexingWorker,
)

SOURCE_ID = 50
ATTEMPT_ID = 101


class FakeService:
    """가짜 서비스. 정해 둔 오류를 내거나, 실제 서비스처럼 완료를 기록한다."""

    def __init__(self, sources: InMemorySourceRepository, error: Exception | None = None):
        self.sources = sources
        self.error = error

    async def index_document(self, document_id, file_ref, source_attempt_id, file_format) -> int:
        if self.error:
            raise self.error
        await self.sources.mark_completed(int(document_id), int(source_attempt_id))
        return 2


class FakeCallback:
    """가짜 콜백. 보낸 내용을 기록한다."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.sent: list[tuple] = []

    async def send_indexing_result(self, document_id, source_attempt_id, status, failure_code) -> None:
        self.sent.append((document_id, source_attempt_id, status, failure_code))
        if self.fail:
            raise ConnectionError("Spring 응답 없음")


def build(error: Exception | None = None, callback: FakeCallback | None = None, attempt=None):
    """worker와 도구를 만든다. 기본은 처리 중인 시도 101, 콜백 연결됨."""
    repo = InMemorySourceRepository(
        file_formats={SOURCE_ID: "PDF"},
        attempts={ATTEMPT_ID: attempt or ProcessingAttempt(source_id=SOURCE_ID)},
    )
    callback = callback if callback is not None else FakeCallback()
    worker = DocumentIndexingWorker(FakeService(repo, error), repo, callback)
    return worker, repo, callback


def run(worker):
    asyncio.run(worker.run(str(SOURCE_ID), "a.pdf", str(ATTEMPT_ID), "PDF"))


# ---------- 정상 (2개) ----------

def test_send_completed_after_success():
    # 정상 1: 성공하면 COMPLETED로 콜백한다. (완료 기록은 서비스 몫)
    worker, repo, callback = build()

    run(worker)

    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert callback.sent == [(str(SOURCE_ID), str(ATTEMPT_ID), COMPLETED, None)]


def test_no_error_without_callback():
    # 정상 2: 콜백이 아직 연결되지 않아도 오류 없이 끝난다. (AI-API-006 전까지)
    repo = InMemorySourceRepository({SOURCE_ID: "PDF"}, {ATTEMPT_ID: ProcessingAttempt(source_id=SOURCE_ID)})
    worker = DocumentIndexingWorker(FakeService(repo), repo)

    run(worker)

    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED


# ---------- 실패 기록 (2개) ----------

@pytest.mark.parametrize(
    ("error", "failure_code", "failure_reason"),
    [
        (DocumentIndexingError.unprocessable("파일이 비어 있거나 손상되어 읽을 수 없습니다."),
         "AI_INPUT_UNPROCESSABLE", "파일이 비어 있거나 손상되어 읽을 수 없습니다."),
        (DocumentIndexingError.unavailable("임베딩 생성에 실패했습니다."),
         "AI_SERVICE_UNAVAILABLE", "임베딩 생성에 실패했습니다."),
        (TypeError("버그"), INTERNAL_ERROR_CODE, INTERNAL_ERROR_REASON),
    ],
    ids=["unprocessable", "unavailable", "bug"],
)
def test_record_failure_then_callback(error, failure_code, failure_reason):
    # 실패 기록 1: 실패 코드·사유를 DB에 먼저 기록하고, 그다음 FAILED로 콜백한다.
    worker, repo, callback = build(error)

    run(worker)

    attempt = repo.attempts[ATTEMPT_ID]
    assert (attempt.status_code, attempt.failure_code, attempt.failure_reason) == (
        FAILED, failure_code, failure_reason
    )
    assert callback.sent == [(str(SOURCE_ID), str(ATTEMPT_ID), FAILED, failure_code)]


def test_bug_message_not_recorded():
    # 실패 기록 2: 코드 버그의 오류 문구는 기록하지 않는다. (원문이 섞일 수 있음)
    worker, repo, _ = build(ValueError("원문 일부 고려"))

    run(worker)

    assert "고려" not in repo.attempts[ATTEMPT_ID].failure_reason


# ---------- 기록·콜백 없음 (3개) ----------

def test_skip_when_attempt_mismatch():
    # 막힘 1: 시도가 맞지 않으면 기록도 콜백도 하지 않는다.
    worker, repo, callback = build(AttemptMismatchError("처리 중인 INDEXING 시도를 찾을 수 없습니다."))

    run(worker)

    assert repo.attempts[ATTEMPT_ID].status_code == PROCESSING
    assert callback.sent == []


def test_no_callback_when_failure_record_fails(monkeypatch):
    # 막힘 2: 실패 기록마저 실패하면 콜백하지 않는다. (DB 먼저, 콜백은 그다음)
    worker, repo, callback = build(DocumentIndexingError.unavailable("임베딩 생성에 실패했습니다."))

    async def broken(*args):
        raise ConnectionError("DB 연결 실패")

    monkeypatch.setattr(repo, "mark_failed", broken)

    run(worker)

    assert callback.sent == []


def test_callback_error_not_raised():
    # 막힘 3: 콜백 전송이 실패해도 예외를 밖으로 내지 않는다. 결과는 이미 DB에 있다.
    worker, repo, callback = build(callback=FakeCallback(fail=True))

    run(worker)

    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert len(callback.sent) == 1
