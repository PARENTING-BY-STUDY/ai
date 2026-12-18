"""AI-API-003 · LLM 출력 검증 단위 테스트 (LLM 호출 없음)"""

import json

import pytest

from app.repositories.learning_context_repository import EvidenceChunk
from app.schemas.learning import (
    LlmNoteBlock,
    LlmOption,
    LlmQuestion,
    NoteBlockType,
    QuestionKind,
)
from app.validators.learning_validator import (
    LlmOutputFormatError,
    RejectReason,
    ValidationContext,
    parse_content_output,
    validate_note,
    validate_questions,
)

EVIDENCE = [EvidenceChunk("50", "loc-1", "p.3", "광합성은 엽록체에서 일어난다.")]


@pytest.fixture
def context():
    base = ValidationContext.build(EVIDENCE, ["concept-1"])
    blocks = validate_note([LlmNoteBlock(block_ref="block-1", type="QA", content="광합성 장소 → 엽록체",
                                         locator_ids=["loc-1"])], base)
    return base.with_blocks(blocks)


def question(**fields) -> LlmQuestion:
    # 공통 필드가 모두 맞는 기본 문항. 테스트마다 바꿀 필드만 덮어쓴다.
    base = {"prompt": "광합성은 핵에서 일어난다.", "concept_refs": ["concept-1"],
            "note_block_ref": "block-1", "locator_ids": ["loc-1"]}
    return LlmQuestion(**(base | fields))


def options(*correct: bool, texts=("엽록체", "핵", "액포", "세포벽")):
    return [LlmOption(text=text, is_correct=flag) for text, flag in zip(texts, correct)]


# ---------- 문자열 파싱 ----------

def test_parse_accepts_code_fence_and_loose_ids():
    raw = "```json\n" + json.dumps({"note_blocks": [{"block_ref": 1, "type": "QA", "content": "a",
                                                     "locator_ids": "loc-1"}]}) + "\n```"
    output = parse_content_output(raw)
    assert output.note_blocks[0].block_ref == "1"
    assert output.note_blocks[0].locator_ids == ["loc-1"]
    assert output.timer_ox == []


@pytest.mark.parametrize("raw", ["JSON 아님", "[]", '{"note_blocks": "문자열"}'])
def test_parse_rejects_wrong_format(raw):
    with pytest.raises(LlmOutputFormatError):
        parse_content_output(raw)


# ---------- 노트 칸 ----------

def test_note_keeps_only_valid_blocks():
    context = ValidationContext.build(EVIDENCE, ["concept-1"])
    blocks = validate_note([
        LlmNoteBlock(block_ref="block-1", type="QA", content="광합성 장소 → 엽록체", locator_ids=["loc-1"]),
        LlmNoteBlock(block_ref="block-1", type="SUMMARY", content="중복 blockRef", locator_ids=["loc-1"]),
        LlmNoteBlock(block_ref="block-2", type="MEMO", content="9종 밖", locator_ids=["loc-1"]),
        LlmNoteBlock(block_ref="block-3", type="SUMMARY", content="근거 없음", locator_ids=["없는-위치"]),
        LlmNoteBlock(block_ref="block-4", type="SUMMARY", content="  ", locator_ids=["loc-1"]),
        LlmNoteBlock(block_ref="block-5", type="CONFUSION", content="엽록체 ≠ 핵", locator_ids=["loc-1"]),
    ], context)
    assert [b.block_ref for b in blocks] == ["block-1", "block-5"]
    assert blocks[1].type is NoteBlockType.CONFUSION
    # documentId·locator는 LLM이 아니라 저장소 값으로 채운다.
    assert blocks[0].sources[0].model_dump() == {"documentId": "50", "locatorId": "loc-1", "locator": "p.3"}


# ---------- 문항 공통 ----------

@pytest.mark.parametrize("fields, reason", [
    ({"locator_ids": []}, RejectReason.MISSING_EVIDENCE),
    ({"locator_ids": ["다른-자료"]}, RejectReason.MISSING_EVIDENCE),
    ({"concept_refs": ["concept-9"]}, RejectReason.INVALID),
    ({"note_block_ref": "block-9"}, RejectReason.INVALID),
    ({"prompt": ""}, RejectReason.INVALID),
    ({"answer": None}, RejectReason.INVALID),
])
def test_ox_rejections(context, fields, reason):
    check = validate_questions(QuestionKind.TIMER_OX, [question(**({"answer": False} | fields))], context)
    assert check.valid == []
    assert check.rejected[0][0] is reason


def test_ox_valid_and_duplicate(context):
    items = [question(answer=False), question(prompt="광합성은  핵에서 일어난다!", answer=True)]
    check = validate_questions(QuestionKind.TIMER_OX, items, context)
    assert len(check.valid) == 1
    assert check.valid[0].answer is False
    assert check.rejected[0][0] is RejectReason.DUPLICATE
    assert check.regenerate_count == 0  # 중복은 다시 만들지 않는다.


def test_unknown_concept_refs_are_removed(context):
    check = validate_questions(QuestionKind.TIMER_OX,
                               [question(answer=True, concept_refs=["concept-1", "concept-9"])], context)
    assert check.valid[0].concept_refs == ["concept-1"]


# ---------- 4지선다 ----------

@pytest.mark.parametrize("opts", [
    options(True, False, False),  # 보기 3개
    options(True, True, False, False),  # 정답 2개
    options(False, False, False, False),  # 정답 0개
    options(True, False, False, False, texts=("엽록체", "핵", "핵", "액포")),  # 같은 보기
])
def test_multiple_choice_rejections(context, opts):
    check = validate_questions(QuestionKind.MULTIPLE_CHOICE, [question(options=opts)], context)
    assert check.valid == []
    assert check.rejected[0][0] is RejectReason.INVALID


def test_multiple_choice_valid(context):
    check = validate_questions(QuestionKind.MULTIPLE_CHOICE,
                               [question(options=options(True, False, False, False))], context)
    assert [o.is_correct for o in check.valid[0].options] == [True, False, False, False]


# ---------- 주관식 ----------

SUBJECTIVE = {"type": "DEFINITION", "reference_answer": "엽록체는 광합성이 일어나는 세포 소기관이다.",
              "grading_criteria": "광합성 장소라는 의미가 있으면 정답", "keywords": ["광합성", " ", "광합성"]}


@pytest.mark.parametrize("override", [
    {"type": "ESSAY"}, {"reference_answer": ""}, {"grading_criteria": ""}, {"keywords": []},
])
def test_subjective_rejections(context, override):
    check = validate_questions(QuestionKind.SUBJECTIVE, [question(**(SUBJECTIVE | override))], context)
    assert check.valid == []
    assert check.rejected[0][0] is RejectReason.INVALID


def test_subjective_valid(context):
    check = validate_questions(QuestionKind.SUBJECTIVE, [question(**SUBJECTIVE)], context)
    data = check.valid[0].model_dump()
    assert data["type"] == "DEFINITION"
    assert data["gradingData"]["keywords"] == ["광합성"]  # 빈 값·중복 정리
