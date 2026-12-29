"""AI-API-003 · 생성 결과 저장과 실패 기록 단위 테스트 (LLM·DB 호출 없음)"""

import asyncio

import pytest
from psycopg import DataError, IntegrityError, OperationalError
from psycopg_pool import PoolTimeout

from app.repositories.learning_content_repository import InMemoryLearningContentRepository
from app.repositories.learning_context_repository import InMemoryLearningContextRepository
from app.repositories.source_repository import COMPLETED, FAILED, PROCESSING
from app.services.learning_content_service import (
    NO_EVIDENCE_REASON,
    STORAGE_FAILED_REASON,
    STORAGE_REJECTED_REASON,
    LearningContentService,
)
from app.workers.document_indexing_worker import INTERNAL_ERROR_CODE
from app.workers.learning_content_worker import LearningContentWorker
from tests.unit.test_learning_service import REQUEST, FakeLlm, content, make, ox, repo, subjective

GOOD = content(subjective_items=[subjective("엽록체를 정의하세요.")])


def run(results, *responses, llm=None):
    llm = llm or FakeLlm(*responses)
    asyncio.run(LearningContentWorker(make(llm, repo(), results=results), results).run(REQUEST, "101"))
    return llm


def test_same_attempt_does_not_generate_or_save_twice():
    results = InMemoryLearningContentRepository(subtopics=(1, 2))
    run(results, GOOD)
    saved = results.contents[1]
    llm = run(results)
    assert llm.prompts == []
    assert results.contents[1] is saved


def test_retry_with_all_subtopics_saved_only_completes():
    # 재시도 때 이미 저장된 소주제만 남았다면 유료 생성 없이 완료를 기록한다.
    results = InMemoryLearningContentRepository()
    results.contents[1] = object()
    llm = run(results)
    assert (llm.prompts, results.status) == ([], COMPLETED)


def test_overlapping_request_keeps_first_result():
    # 두 요청이 함께 생성하는 동안 다른 요청이 먼저 저장한 경우다.
    results = InMemoryLearningContentRepository(subtopics=(1, 2))
    first = object()

    class SlowLlm(FakeLlm):
        async def generate(self, prompt):
            results.contents[1] = first
            return await super().generate(prompt)

    run(results, llm=SlowLlm(GOOD))
    assert results.contents[1] is first


def test_result_is_kept_when_another_subtopic_failed_first():
    results = InMemoryLearningContentRepository(subtopics=(1, 2), status=FAILED)
    run(results, GOOD)
    assert results.contents[1] is not None
    assert results.status == FAILED


def test_late_result_is_kept_after_retry_started():
    # 소주제 1을 만드는 동안 소주제 2가 먼저 실패했고, Spring이 실패를 반영해 재시도 102까지 시작한 상황이다.
    # 뒤늦게 끝난 소주제 1의 결과를 버리면 재시도에서 같은 내용을 또 만들어야 하므로 저장한다. (DOC-API-004)
    results = InMemoryLearningContentRepository(subtopics=(1, 2))

    class SlowLlm(FakeLlm):
        async def generate(self, prompt):
            # AI 응답을 기다리는 사이에 시도 101은 실패로 끝나고 재시도 102가 시작된다.
            if results.attempt_id == 101:
                await results.mark_failed(101, "AI_SERVICE_UNAVAILABLE", "사유")
                results.start_retry(102)
            return await super().generate(prompt)

    run(results, llm=SlowLlm(GOOD))
    kept = results.contents[1]
    assert kept is not None
    # 옛 시도의 저장은 진행 중인 재시도의 상태를 바꾸지 않는다.
    assert (results.attempt_id, results.status) == (102, PROCESSING)

    # 재시도는 소주제 1을 다시 만들지 않는다. (LLM 호출 0회)
    llm = FakeLlm()
    asyncio.run(LearningContentWorker(make(llm, repo(), results=results), results).run(REQUEST, "102"))
    assert llm.prompts == []
    assert results.contents[1] is kept


def test_retry_generates_only_failed_subtopic():
    # 소주제 1이 실패하면 2·3이 성공해도 시도는 FAILED다. 재시도는 1만 새로 만든다. (DOC-009)
    results = InMemoryLearningContentRepository(subtopics=(1, 2, 3))

    def run_all(*first_responses):
        for no, responses in ((1, first_responses), (2, (GOOD,)), (3, (GOOD,))):
            llm = FakeLlm(*responses)
            worker = LearningContentWorker(make(llm, repo(), results=results), results)
            request = REQUEST.model_copy(update={"subtopic_id": str(no)})
            asyncio.run(worker.run(request, str(results.attempt_id)))
            yield len(llm.prompts)

    first = list(run_all(ConnectionError()))
    kept = results.contents[2], results.contents[3]
    assert first[1:] == [1, 1] and None not in kept
    assert (results.contents[1], results.status) == (None, FAILED)

    results.attempt_id, results.status = 102, PROCESSING
    assert list(run_all(GOOD)) == [1, 0, 0]
    assert (results.contents[2], results.contents[3]) == kept
    assert results.status == COMPLETED


def test_content_without_playable_activity_is_not_saved():
    # 저장하면 재시도 때 다시 만들지 않으므로, O/X 2개뿐인 결과는 실패로 남긴다. (DOC-009)
    results = InMemoryLearningContentRepository()
    run(results, content([ox("광합성은 엽록체에서 일어난다."), ox("광합성은 핵에서 일어난다.", False)]))
    assert results.contents[1] is None
    assert (results.status, results.failure[0]) == (FAILED, "AI_INPUT_UNPROCESSABLE")
    # AI 결과가 부족한 422는 다시 만들면 성공할 수 있으므로, 재시도를 막는 "근거 0건" 사유를 쓰지 않는다.
    assert results.failure[1] != NO_EVIDENCE_REASON


def test_no_evidence_records_its_own_reason():
    # 원문 근거가 0건이면 LLM을 부르지 않고, Spring이 재시도를 건너뛸 수 있게 전용 사유를 남긴다. (DOC-API-004)
    results = InMemoryLearningContentRepository()
    llm = FakeLlm()
    # 원문이 하나도 없는 자료를 흉내 낸다.
    service = LearningContentService(llm, InMemoryLearningContextRepository([], []), results)
    asyncio.run(LearningContentWorker(service, results).run(REQUEST, str(results.attempt_id)))
    assert llm.prompts == []
    # 상수 대신 문구를 그대로 적는다. backend와 약속한 문구가 실수로 바뀌면 이 테스트가 실패한다.
    assert results.status == FAILED
    assert results.failure == ("AI_INPUT_UNPROCESSABLE", "문항을 만들 원문 근거가 없습니다.")


@pytest.mark.parametrize(("method", "error", "code", "reason"), [
    ("save_content", ConnectionError(), "AI_SERVICE_UNAVAILABLE", STORAGE_FAILED_REASON),
    ("save_content", OperationalError(), "AI_SERVICE_UNAVAILABLE", STORAGE_FAILED_REASON),
    ("save_content", PoolTimeout(), "AI_SERVICE_UNAVAILABLE", STORAGE_FAILED_REASON),
    ("save_content", IntegrityError("문항 원문"), INTERNAL_ERROR_CODE, STORAGE_REJECTED_REASON),
    ("save_content", DataError("문항 원문"), INTERNAL_ERROR_CODE, STORAGE_REJECTED_REASON),
    ("is_prepared", ConnectionError(), "AI_SERVICE_UNAVAILABLE", STORAGE_FAILED_REASON),
])
def test_storage_failure_is_recorded(monkeypatch, caplog, method, error, code, reason):
    results = InMemoryLearningContentRepository()

    async def fail(*args):
        raise error

    monkeypatch.setattr(results, method, fail)
    run(results, GOOD)
    assert (results.status, results.failure) == (FAILED, (code, reason))
    assert "문항 원문" not in caplog.text


def test_unexpected_error_is_recorded_without_detail(monkeypatch):
    results = InMemoryLearningContentRepository()
    service = make(FakeLlm(), repo(), results=results)

    async def buggy(*args):
        raise TypeError("사용자 원문이 섞인 오류")

    monkeypatch.setattr(service, "generate", buggy)
    asyncio.run(LearningContentWorker(service, results).run(REQUEST, "101"))
    assert results.failure[0] == INTERNAL_ERROR_CODE
    assert "사용자 원문" not in results.failure[1]


# ---------- 완료 알림(AI-API-006) ----------


class FakeCallback:
    """보낸 알림을 목록에 모아 두는 가짜 전송기. error를 주면 전송 실패를 흉내 낸다."""

    def __init__(self, error: Exception | None = None):
        self.sent = []
        self.error = error

    async def send_result(self, *args):
        self.sent.append(args)
        if self.error:
            raise self.error


def run_with_callback(results, callback, *responses, subtopic_id="1"):
    worker = LearningContentWorker(make(FakeLlm(*responses), repo(), results=results), results, callback)
    asyncio.run(worker.run(REQUEST.model_copy(update={"subtopic_id": subtopic_id}), "101"))


def test_completion_is_sent_once_after_last_subtopic():
    results = InMemoryLearningContentRepository(subtopics=(1, 2))
    callback = FakeCallback()
    # 첫 소주제만 저장됐을 때는 아직 끝난 것이 아니므로 알리지 않는다.
    run_with_callback(results, callback, GOOD)
    assert callback.sent == []
    # 마지막 소주제까지 저장되면 완료를 한 번 알린다. 자료 번호는 소주제 번호가 아니라 원본 자료 번호다.
    run_with_callback(results, callback, GOOD, subtopic_id="2")
    assert callback.sent == [("CONTENT_GENERATION", REQUEST.document_ids[0], "101", COMPLETED, None)]


def test_only_first_failure_is_sent():
    # 두 소주제가 모두 실패해도 시도는 하나이므로, 실패를 먼저 기록한 쪽만 알린다.
    results = InMemoryLearningContentRepository(subtopics=(1, 2))
    callback = FakeCallback()
    run_with_callback(results, callback, ConnectionError())
    run_with_callback(results, callback, ConnectionError(), subtopic_id="2")
    assert callback.sent == [
        ("CONTENT_GENERATION", REQUEST.document_ids[0], "101", FAILED, "AI_SERVICE_UNAVAILABLE")
    ]


def test_success_after_other_failure_is_not_sent():
    # 다른 소주제가 먼저 실패한 시도는 이 소주제를 저장해도 완료가 아니다.
    results = InMemoryLearningContentRepository(status=FAILED)
    callback = FakeCallback()
    run_with_callback(results, callback, GOOD)
    assert results.contents[1] is not None
    assert callback.sent == []


def test_late_result_is_saved_but_not_sent():
    # 실패한 시도 101 뒤에 재시도 102가 시작됐고, 101의 작업이 뒤늦게 끝난 상황이다.
    results = InMemoryLearningContentRepository(status=FAILED)
    results.start_retry(102)
    callback = FakeCallback()
    run_with_callback(results, callback, GOOD)
    # 결과는 저장해 재시도에서 다시 만들지 않게 한다.
    assert results.contents[1] is not None
    # 모든 소주제가 준비됐어도 옛 시도는 완료를 기록하거나 알리지 않는다. 완료는 재시도 102가 알린다.
    assert (results.attempt_id, results.status) == (102, PROCESSING)
    assert callback.sent == []


def test_unsaved_failure_is_not_sent(monkeypatch):
    # 실패를 DB에 저장하지 못했으면 Spring이 읽을 결과가 없으므로 알리지 않는다.
    results = InMemoryLearningContentRepository()

    async def broken(*args):
        raise OperationalError()

    monkeypatch.setattr(results, "mark_failed", broken)
    callback = FakeCallback()
    run_with_callback(results, callback, ConnectionError())
    assert callback.sent == []


@pytest.mark.parametrize(("response", "status"), [(GOOD, COMPLETED), (ConnectionError(), FAILED)])
def test_callback_error_does_not_change_saved_result(response, status):
    # 알림 전송이 실패해도 예외가 밖으로 나오지 않고, 이미 저장한 결과도 바뀌지 않는다.
    results = InMemoryLearningContentRepository()
    callback = FakeCallback(error=RuntimeError("전송 실패"))
    run_with_callback(results, callback, response)
    assert len(callback.sent) == 1
    assert results.status == status


def test_result_is_saved_without_callback():
    # 서비스 토큰이 없어 전송기가 없는 환경에서도 저장은 끝까지 된다.
    results = InMemoryLearningContentRepository()
    run_with_callback(results, None, GOOD)
    assert results.status == COMPLETED
