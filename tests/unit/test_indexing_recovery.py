"""중단된 색인 정리 및 콜백 단위 테스트 (AI-API-006)"""

import asyncio

from app.repositories.source_repository import (
    COMPLETED,
    FAILED,
    PROCESSING,
    InMemorySourceRepository,
    ProcessingAttempt,
)
from app.workers.indexing_recovery import INTERRUPTED_CODE, INTERRUPTED_REASON, fail_interrupted, notify_interrupted


class FakeCallback:
    """가짜 콜백. 보낸 내용을 기록하고, 정해 둔 자료에서만 실패한다."""

    def __init__(self, fail_on: str | None = None):
        self.fail_on = fail_on
        self.sent: list[tuple] = []

    async def send_indexing_result(self, document_id, source_attempt_id, status, failure_code) -> None:
        self.sent.append((document_id, source_attempt_id, status, failure_code))
        if document_id == self.fail_on:
            raise ConnectionError("Spring 응답 없음")


# ---------- 실패 기록 (3개) ----------

def test_fail_only_processing_indexing():
    # 기록 1: 처리 중인 색인만 실패로 바꾼다. 끝난 색인과 다른 단계는 그대로 둔다.
    repo = InMemorySourceRepository(attempts={
        101: ProcessingAttempt(source_id=50),
        102: ProcessingAttempt(source_id=51),
        103: ProcessingAttempt(source_id=52, status_code=COMPLETED),
        104: ProcessingAttempt(source_id=53, stage_code="CONTENT_GENERATION"),
    })

    interrupted = asyncio.run(fail_interrupted(repo))

    assert interrupted == [(50, 101), (51, 102)]
    assert (repo.attempts[101].status_code, repo.attempts[101].failure_code, repo.attempts[101].failure_reason) == (
        FAILED, INTERRUPTED_CODE, INTERRUPTED_REASON
    )
    assert repo.attempts[103].status_code == COMPLETED
    assert repo.attempts[104].status_code == PROCESSING


def test_nothing_to_fail():
    # 기록 2: 하다 만 색인이 없으면 빈 목록이다.
    assert asyncio.run(fail_interrupted(InMemorySourceRepository())) == []


def test_database_error_does_not_stop_server(monkeypatch):
    # 기록 3: DB 오류로 정리하지 못해도 예외를 내지 않아 서버는 켜진다.
    repo = InMemorySourceRepository()

    async def broken(*args):
        raise ConnectionError("DB 연결 실패")

    monkeypatch.setattr(repo, "fail_all_processing", broken)

    assert asyncio.run(fail_interrupted(repo)) == []


# ---------- 콜백 (2개) ----------

def test_notify_all_even_if_one_fails():
    # 콜백 1: 한 건이 실패해도 나머지를 계속 알린다.
    callback = FakeCallback(fail_on="50")

    asyncio.run(notify_interrupted([(50, 101), (51, 102)], callback))

    assert callback.sent == [
        ("50", "101", FAILED, INTERRUPTED_CODE),
        ("51", "102", FAILED, INTERRUPTED_CODE),
    ]


def test_no_notify_without_callback():
    # 콜백 2: 서비스 토큰이 없어 콜백이 연결되지 않아도 오류 없이 끝난다.
    asyncio.run(notify_interrupted([(50, 101)], None))
