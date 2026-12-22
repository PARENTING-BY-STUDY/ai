"""AI-API-003 · 생성 결과 저장과 실패 기록 단위 테스트 (LLM·DB 호출 없음)"""

import asyncio

import pytest
from psycopg import DataError, IntegrityError, OperationalError
from psycopg_pool import PoolTimeout

from app.repositories.learning_content_repository import InMemoryLearningContentRepository
from app.repositories.source_repository import COMPLETED, FAILED, PROCESSING
from app.services.learning_content_service import STORAGE_FAILED_REASON, STORAGE_REJECTED_REASON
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


def test_late_result_of_applied_attempt_is_dropped():
    # Spring이 실패를 반영한 뒤 끝난 작업은 저장하지 않는다.
    results = InMemoryLearningContentRepository(subtopics=(1, 2), status=FAILED)
    results.applied = True
    run(results, GOOD)
    assert results.contents[1] is None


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
