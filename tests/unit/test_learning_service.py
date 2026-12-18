"""AI-API-003 · 학습 콘텐츠 생성 서비스 단위 테스트

실제 OpenAI 대신 정해 둔 응답을 차례로 돌려주는 가짜 LLM을 쓴다.
"""

import asyncio
import json

import pytest

from app.repositories.learning_context_repository import (
    ConceptContext,
    EvidenceChunk,
    InMemoryLearningContextRepository,
)
from app.schemas.learning import SubtopicContentRequest
from app.services.learning_content_service import (
    LearningContentError,
    LearningContentService,
    limit_evidence,
)

REQUEST = SubtopicContentRequest(subtopic_id="topic-1", document_ids=["50"], concept_refs=["concept-1"])


class FakeLlm:
    """responses를 순서대로 돌려준다. 항목이 예외면 그 예외를 던진다. 받은 프롬프트는 prompts에 쌓인다."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def repo(extra_documents: bool = False):
    evidence = [EvidenceChunk("50", "loc-1", "p.3", "광합성은 엽록체에서 일어난다. 핵에서는 일어나지 않는다.")]
    if extra_documents:
        # 허용되지 않은 자료. 프롬프트에 들어가면 안 된다.
        evidence.append(EvidenceChunk("99", "loc-9", "p.1", "다른 회원의 비밀 자료"))
    concepts = [ConceptContext("concept-1", "엽록체", "광합성이 일어나는 세포 소기관", confusions=("핵",))]
    return InMemoryLearningContextRepository(evidence, concepts)


def ox(prompt: str, answer: bool = True, locator_ids=("loc-1",)) -> dict:
    return {"prompt": prompt, "concept_refs": ["concept-1"], "answer": answer,
            "note_block_ref": "block-1", "locator_ids": list(locator_ids)}


def choice(prompt: str) -> dict:
    return {"prompt": prompt, "concept_refs": ["concept-1"], "note_block_ref": "block-1", "locator_ids": ["loc-1"],
            "options": [{"text": "엽록체", "is_correct": True}, {"text": "핵", "is_correct": False},
                        {"text": "액포", "is_correct": False}, {"text": "세포벽", "is_correct": False}]}


def subjective(prompt: str) -> dict:
    return {"prompt": prompt, "concept_refs": ["concept-1"], "note_block_ref": "block-1", "locator_ids": ["loc-1"],
            "type": "DEFINITION", "reference_answer": "광합성이 일어나는 세포 소기관",
            "grading_criteria": "광합성 장소 의미 포함", "keywords": ["광합성"]}


def content(timer_ox=(), multiple_choice=(), subjective_items=(), blocks=None) -> str:
    if blocks is None:
        blocks = [{"block_ref": "block-1", "type": "QA", "content": "광합성 장소 → 엽록체", "locator_ids": ["loc-1"]}]
    return json.dumps({"note_blocks": blocks, "timer_ox": list(timer_ox),
                       "multiple_choice": list(multiple_choice), "subjective": list(subjective_items)},
                      ensure_ascii=False)


def regen(*items) -> str:
    return json.dumps({"questions": list(items)}, ensure_ascii=False)


def run(service, request=REQUEST):
    return asyncio.run(service.generate(request, "101"))


def test_happy_path_returns_spec_shape():
    llm = FakeLlm(content([ox("광합성은 핵에서 일어난다.", False)], [choice("광합성 장소는?")],
                          [subjective("엽록체를 정의하세요.")]))
    result = run(LearningContentService(llm, repo())).model_dump()

    assert result["subtopicId"] == "topic-1"
    assert result["noteChapter"]["blocks"][0]["blockRef"] == "block-1"
    assert set(result["questions"]) == {"TIMER_OX", "MULTIPLE_CHOICE", "SUBJECTIVE"}
    assert result["questions"]["TIMER_OX"][0]["sources"] == [{"documentId": "50", "locatorId": "loc-1", "locator": "p.3"}]
    assert len(llm.prompts) == 1  # 모두 통과하면 재생성하지 않는다.
    # 혼동 개념이 프롬프트에 들어가 함정 O/X 재료가 된다.
    assert "confused_with" in llm.prompts[0]


def test_only_missing_evidence_question_is_regenerated():
    llm = FakeLlm(
        content([ox("정상 문항", True), ox("근거 없는 문항", False, locator_ids=())]),
        regen(ox("새로 만든 문항", False)),
    )
    result = run(LearningContentService(llm, repo()))
    prompts = [q.prompt for q in result.questions.timer_ox]
    assert prompts == ["정상 문항", "새로 만든 문항"]  # 정상 문항은 그대로 유지
    assert len(llm.prompts) == 2
    assert "TIMER_OX 문항 중 1개" in llm.prompts[1]
    assert "정상 문항" in llm.prompts[1]  # 중복을 피하도록 기존 문항을 보여 준다.


def test_question_dropped_after_three_failed_regenerations():
    bad = ox("또 근거 없음", False, locator_ids=())
    llm = FakeLlm(content([ox("정상 문항"), bad]), regen(bad), regen(bad), regen(bad))
    result = run(LearningContentService(llm, repo()))
    assert [q.prompt for q in result.questions.timer_ox] == ["정상 문항"]
    assert len(llm.prompts) == 4  # 첫 생성 1 + 재생성 3


def test_regeneration_llm_failure_keeps_valid_questions():
    llm = FakeLlm(content([ox("정상 문항"), ox("근거 없음", locator_ids=())]), TimeoutError())
    result = run(LearningContentService(llm, repo()))
    assert [q.prompt for q in result.questions.timer_ox] == ["정상 문항"]


def test_limits_each_kind_to_ten():
    llm = FakeLlm(content([ox(f"문항 {i}") for i in range(13)]))
    result = run(LearningContentService(llm, repo()))
    assert len(result.questions.timer_ox) == 10


def test_format_error_is_asked_again_once():
    llm = FakeLlm("JSON 아님", content([ox("정상 문항")]))
    result = run(LearningContentService(llm, repo()))
    assert len(result.questions.timer_ox) == 1
    assert "직전 응답이 약속한 JSON 형식이 아니었다" in llm.prompts[1]


def test_format_error_twice_is_503():
    with pytest.raises(LearningContentError) as error:
        run(LearningContentService(FakeLlm("JSON 아님", "또 아님"), repo()))
    assert error.value.status_code == 503


def test_llm_failure_is_503():
    with pytest.raises(LearningContentError) as error:
        run(LearningContentService(FakeLlm(TimeoutError()), repo()))
    assert error.value.business_code == "AI_SERVICE_UNAVAILABLE"


def test_no_evidence_is_422():
    request = SubtopicContentRequest(subtopic_id="topic-1", document_ids=["77"], concept_refs=["concept-1"])
    llm = FakeLlm()
    with pytest.raises(LearningContentError) as error:
        run(LearningContentService(llm, repo()), request)
    assert error.value.status_code == 422
    assert llm.prompts == []  # 근거가 없으면 LLM을 부르지 않는다.


def test_no_valid_note_block_is_422():
    llm = FakeLlm(content([ox("문항")], blocks=[{"block_ref": "b", "type": "MEMO", "content": "x",
                                                  "locator_ids": ["loc-1"]}]))
    with pytest.raises(LearningContentError) as error:
        run(LearningContentService(llm, repo()))
    assert error.value.status_code == 422


def test_no_valid_question_is_422():
    bad = choice("보기 부족") | {"options": []}
    llm = FakeLlm(content(multiple_choice=[bad]), regen(bad), regen(bad), regen(bad))
    with pytest.raises(LearningContentError) as error:
        run(LearningContentService(llm, repo()))
    assert error.value.status_code == 422


def test_other_documents_never_reach_prompt():
    llm = FakeLlm(content([ox("정상 문항")]))
    run(LearningContentService(llm, repo(extra_documents=True)))
    assert "다른 회원의 비밀 자료" not in llm.prompts[0]


def test_limit_evidence_keeps_order_and_first_chunk():
    chunks = [EvidenceChunk("50", f"loc-{i}", "p.1", "가" * 10) for i in range(5)]
    assert [c.locator_id for c in limit_evidence(chunks, 25)] == ["loc-0", "loc-1"]
    assert len(limit_evidence(chunks, 1)) == 1  # 첫 조각이 길어도 근거 0개가 되지 않는다.
