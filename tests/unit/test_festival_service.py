"""AI-API-004 · 수확제 콘텐츠 생성 서비스 단위 테스트."""

import json

import pytest

from app.repositories.festival_context_repository import (
    BingoFallbackTerm,
    FestivalConceptContext,
    FestivalEvidenceChunk,
    InMemoryFestivalContextRepository,
)
from app.schemas.festival import (
    FestivalContentRequest,
    FestivalEventType,
)
from app.services.festival_content_service import (
    FestivalContentError,
    FestivalContentService,
)


class SequencedLlm:
    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FailingRepository:
    async def load_context(self, game_id, subtopic_ids, *, include_bingo_fallback=False):
        raise RuntimeError("db down")


def _pinpoint_problem(idx: int) -> dict:
    return {
        "sentences": [
            {"sentence_id": f"s-{idx}-1", "text": f"참 문장 {idx}-1"},
            {"sentence_id": f"s-{idx}-2", "text": f"거짓 문장 {idx}-2"},
            {"sentence_id": f"s-{idx}-3", "text": f"참 문장 {idx}-3"},
        ],
        "wrong_sentence_id": f"s-{idx}-2",
        "evidences": [
            {"evidence_id": f"ev-{idx}-1", "excerpt": f"반박 원문 {idx}", "locator_ids": ["loc-1"]},
        ],
        "correct_evidence_id": f"ev-{idx}-1",
        "explanation": f"해설 {idx}",
    }


def _repo() -> InMemoryFestivalContextRepository:
    return InMemoryFestivalContextRepository(
        evidence=[FestivalEvidenceChunk("50", "loc-1", "p.3", "트랜잭션은 원자성과 격리성을 가진다.")],
        concepts=[FestivalConceptContext("c-1", "트랜잭션", "논리적 작업 단위", document_id="50")],
        subtopic_locators={"topic-1": ["loc-1"]},
        bingo_fallback_terms=[
            BingoFallbackTerm("보충용어1", "정리 노트 보충 설명 1", "50", "loc-1", "p.3"),
            BingoFallbackTerm("보충용어2", "정리 노트 보충 설명 2", "50", "loc-1", "p.3"),
        ],
    )


@pytest.mark.anyio
async def test_no_evidence_raises_422():
    service = FestivalContentService(SequencedLlm([]), _repo())
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="PINPOINT", subtopicIds=["unknown-topic"])
    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 422
    assert exc.value.business_code == "AI_INPUT_UNPROCESSABLE"


@pytest.mark.anyio
async def test_repository_failure_raises_503():
    service = FestivalContentService(SequencedLlm([]), FailingRepository())
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="PINPOINT", subtopicIds=["topic-1"])
    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 503
    assert exc.value.business_code == "AI_SERVICE_UNAVAILABLE"


@pytest.mark.anyio
async def test_format_retry_recovers_on_second_attempt():
    valid_json = json.dumps({"problems": [_pinpoint_problem(1), _pinpoint_problem(2), _pinpoint_problem(3)]})
    llm = SequencedLlm(["broken json", valid_json])
    service = FestivalContentService(llm, _repo())
    req = FestivalContentRequest(gameId="game-1", year=2, eventType="PINPOINT", subtopicIds=["topic-1"])

    res = await service.generate(req)
    assert res.year == 2
    assert res.event_type is FestivalEventType.PINPOINT
    assert len(res.content.problems) == 3
    assert len(llm.prompts) == 2


@pytest.mark.anyio
async def test_supplement_generation_fills_missing_problems():
    first = json.dumps({"problems": [_pinpoint_problem(1), _pinpoint_problem(2)]})
    second = json.dumps({"problems": [_pinpoint_problem(3)]})
    llm = SequencedLlm([first, second])
    service = FestivalContentService(llm, _repo())
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="PINPOINT", subtopicIds=["topic-1"])

    res = await service.generate(req)
    assert len(res.content.problems) == 3
    assert len(llm.prompts) == 2


@pytest.mark.anyio
async def test_supplement_failure_falls_back_to_repeating_valid_items():
    first = json.dumps({"problems": [_pinpoint_problem(1)]})
    llm = SequencedLlm([first, TimeoutError("supplement timeout")])
    service = FestivalContentService(llm, _repo(), supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="PINPOINT", subtopicIds=["topic-1"])

    res = await service.generate(req)
    assert len(res.content.problems) == 3
    assert res.content.problems[0].explanation == "해설 1"
    assert res.content.problems[1].explanation == "해설 1"


@pytest.mark.anyio
async def test_speed_bingo_uses_note_fallback_terms_to_reach_nine():
    repo = InMemoryFestivalContextRepository(
        evidence=[FestivalEvidenceChunk("50", "loc-1", "p.3", "트랜잭션은 원자성과 격리성을 가진다.")],
        concepts=[FestivalConceptContext("c-1", "트랜잭션", "논리적 작업 단위", document_id="50")],
        subtopic_locators={"topic-1": ["loc-1"]},
        bingo_fallback_terms=[
            BingoFallbackTerm(f"보충용어{i}", f"정리 노트 보충 설명 {i}", "50", "loc-1", "p.3")
            for i in range(1, 9)
        ],
    )
    first = json.dumps({"terms": [{"term": "원자성", "definition": "전부 반영 또는 취소", "locator_ids": ["loc-1"]}]})
    llm = SequencedLlm([first, json.dumps({"terms": []}), json.dumps({"terms": []})])
    service = FestivalContentService(llm, repo, supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="SPEED_BINGO", subtopicIds=["topic-1"])

    res = await service.generate(req)
    assert len(res.content.terms) == 9
    assert len({t.term for t in res.content.terms}) == 9
    assert [t.term for t in res.content.terms[:3]] == ["원자성", "보충용어1", "보충용어2"]


@pytest.mark.anyio
async def test_speed_bingo_raises_422_when_still_under_nine_after_fallback():
    first = json.dumps({"terms": [{"term": "원자성", "definition": "전부 반영 또는 취소", "locator_ids": ["loc-1"]}]})
    llm = SequencedLlm([first, json.dumps({"terms": []}), json.dumps({"terms": []})])
    service = FestivalContentService(llm, _repo(), supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="SPEED_BINGO", subtopicIds=["topic-1"])

    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 422
    assert exc.value.business_code == "AI_INPUT_UNPROCESSABLE"


@pytest.mark.anyio
async def test_speed_bingo_propagates_503_when_supplement_fails_and_under_nine():
    first = json.dumps({"terms": [{"term": "원자성", "definition": "전부 반영 또는 취소", "locator_ids": ["loc-1"]}]})
    llm = SequencedLlm([first, TimeoutError("supplement timeout")])
    service = FestivalContentService(llm, _repo(), supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="SPEED_BINGO", subtopicIds=["topic-1"])

    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 503
    assert exc.value.business_code == "AI_SERVICE_UNAVAILABLE"


@pytest.mark.anyio
async def test_speed_bell_missing_mismatch_side_raises_422():
    only_match = json.dumps(
        {"pairs": [{"question": "Q1", "answer": "A1", "is_match": True, "locator_ids": ["loc-1"]}]}
    )
    llm = SequencedLlm([only_match, only_match, only_match])
    service = FestivalContentService(llm, _repo(), supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="SPEED_BELL", subtopicIds=["topic-1"])

    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 422
    assert exc.value.business_code == "AI_INPUT_UNPROCESSABLE"


@pytest.mark.anyio
async def test_supplement_503_is_propagated_when_no_valid_items_collected():
    empty_first = json.dumps({"problems": []})
    llm = SequencedLlm([empty_first, TimeoutError("llm down")])
    service = FestivalContentService(llm, _repo(), supplement_rounds=2)
    req = FestivalContentRequest(gameId="game-1", year=1, eventType="PINPOINT", subtopicIds=["topic-1"])

    with pytest.raises(FestivalContentError) as exc:
        await service.generate(req)
    assert exc.value.status_code == 503
    assert exc.value.business_code == "AI_SERVICE_UNAVAILABLE"
