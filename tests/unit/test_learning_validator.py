"""AI-API-003 · LLM 출력 검증 단위 테스트 (LLM 호출 없음)"""

import json

import pytest

from app.repositories.learning_context_repository import EvidenceChunk
from app.schemas.learning import (
    LlmNoteBlock,
    LlmOption,
    LlmQuestion,
    NoteBlockType,
    OxVerdict,
    QuestionKind,
)
from app.validators.learning_validator import (
    LlmOutputFormatError,
    RejectReason,
    ValidationContext,
    apply_ox_verdicts,
    parse_content_output,
    parse_ox_verification_output,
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
        LlmNoteBlock(block_ref="block-5", type="COMMON_CONFUSION", content="엽록체 ≠ 핵", locator_ids=["loc-1"]),
        # 예전 이름(ERD에 없는 값)은 9종 밖으로 보고 버린다.
        LlmNoteBlock(block_ref="block-6", type="CONFUSION", content="옛 이름", locator_ids=["loc-1"]),
    ], context)
    assert [b.block_ref for b in blocks] == ["block-1", "block-5"]
    assert blocks[1].type is NoteBlockType.COMMON_CONFUSION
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


# ---------- 리뷰 반영 ----------


def test_note_block_types_match_erd_check_constraint():
    # ERD tbl_note_block.type CHECK 값과 같아야 Spring 저장 시 제약 조건에 걸리지 않는다.
    assert {t.value for t in NoteBlockType} == {
        "QA", "CONCEPT_MAP", "COMPARISON_TABLE", "TIMELINE", "FORMULA_EXAMPLE",
        "EXCERPT_EXPLANATION", "CODE_OUTPUT", "COMMON_CONFUSION", "SUMMARY",
    }


def test_parse_keeps_other_items_when_one_item_is_broken(context):
    raw = json.dumps({
        "note_blocks": [{"block_ref": "block-1", "type": "QA", "content": "a", "locator_ids": None}],
        "timer_ox": [
            {"prompt": "정상", "concept_refs": ["concept-1"], "answer": True,
             "note_block_ref": "block-1", "locator_ids": ["loc-1"]},
            {"prompt": "근거 null", "concept_refs": ["concept-1"], "answer": True,
             "note_block_ref": "block-1", "locator_ids": None},
            {"prompt": "정답 형식 틀림", "answer": "아마도"},
            "문자열 문항",
        ],
        "multiple_choice": None,
    })
    output = parse_content_output(raw)  # 형식 오류로 통째로 버리지 않는다.
    assert output.note_blocks[0].locator_ids == []
    assert output.multiple_choice == []
    check = validate_questions(QuestionKind.TIMER_OX, output.timer_ox, context)
    assert [q.prompt for q in check.valid] == ["정상"]
    assert [reason for reason, _ in check.rejected] == [
        RejectReason.MISSING_EVIDENCE, RejectReason.INVALID, RejectReason.INVALID,
    ]
    assert check.regenerate_count == 3


def test_ox_contradicting_source_is_rejected(context):
    # 리뷰 재현: 원문에 광합성은 핵에서 일어나지 않는다고 되어 있는데 정답을 O로 단 문항
    check = validate_questions(QuestionKind.TIMER_OX, [
        question(prompt="광합성은 핵에서 일어난다.", answer=True),
        question(prompt="광합성은 식물 세포의 핵에서 일어난다.", answer=False),
        question(prompt="광합성은 엽록체에서 일어난다.", answer=True),
        question(prompt="원문으로 확정할 수 없는 문장", answer=True),
        question(prompt="판정이 빠진 문장", answer=False),
    ], context)
    verdicts = {0: OxVerdict.REFUTED, 1: OxVerdict.REFUTED, 2: OxVerdict.SUPPORTED, 3: OxVerdict.UNCERTAIN}
    apply_ox_verdicts(check, verdicts)
    assert [(q.prompt, q.answer) for q in check.valid] == [
        ("광합성은 식물 세포의 핵에서 일어난다.", False),
        ("광합성은 엽록체에서 일어난다.", True),
    ]
    assert [reason for reason, _ in check.rejected] == [RejectReason.ANSWER_MISMATCH] * 3
    assert check.regenerate_count == 3


@pytest.mark.parametrize("index", [False, True, 0.0, 1.0, -1, "-1", "1.0", None])
def test_invalid_verdict_index_cannot_vote_for_another_question(index):
    raw = json.dumps({"results": [
        {"index": index, "verdict": "SUPPORTED"},
        {"index": "2", "verdict": "REFUTED"},
    ]})
    assert parse_ox_verification_output(raw) == {2: OxVerdict.REFUTED}


def test_parse_ox_verification_output():
    # 같은 번호에 참·거짓·참이 오더라도 다수결로 정답을 확정하지 않는다. (AI-API-003)
    raw = json.dumps({"results": [
        {"index": 0, "verdict": "SUPPORTED"},
        {"index": 0, "verdict": "REFUTED"},  # 판정 충돌
        {"index": 0, "verdict": "SUPPORTED"},  # 이후에도 충돌 유지
        {"index": 1, "verdict": "MAYBE"},  # 모르는 값 → 판정 없음
        {"verdict": "REFUTED"},  # 번호 없음 → 무시
        "문자열",
        {"index": "2", "verdict": "REFUTED"},
    ]})
    assert parse_ox_verification_output(raw) == {0: OxVerdict.UNCERTAIN, 2: OxVerdict.REFUTED}


@pytest.mark.parametrize("raw", ["JSON 아님", "[]", '{"results": "문자열"}'])
def test_parse_ox_verification_rejects_wrong_format(raw):
    with pytest.raises(LlmOutputFormatError):
        parse_ox_verification_output(raw)