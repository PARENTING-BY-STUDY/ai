"""AI-API-004 · 수확제 콘텐츠 파싱·검증·반복 배치 단위 테스트."""

import json

import pytest

from app.repositories.festival_context_repository import (
    BingoFallbackTerm,
    FestivalEvidenceChunk,
)
from app.schemas.festival import (
    FestivalEventType,
    SourceRef,
    SpeedBellPair,
    SpeedBingoTerm,
)
from app.validators.festival_validator import (
    FestivalValidationContext,
    LlmOutputFormatError,
    fill_pinpoint,
    fill_speed_bell,
    fill_speed_bingo,
    fill_word_puzzle,
    parse_festival_output,
    validate_pinpoint,
    validate_speed_bell,
    validate_speed_bingo,
    validate_word_puzzle,
)


def _ctx() -> FestivalValidationContext:
    return FestivalValidationContext.build(
        [
            FestivalEvidenceChunk("50", "loc-1", "p.3", "원문 1"),
            FestivalEvidenceChunk("50", "loc-2", "p.4", "원문 2"),
        ]
    )


def test_parse_handles_code_fence_and_rejects_non_json():
    fenced = '```json\n{"terms": [{"term": "인덱스", "definition": "검색 구조", "locator_ids": ["loc-1"]}]}\n```'
    parsed = parse_festival_output(FestivalEventType.SPEED_BINGO, fenced)
    assert len(parsed.terms) == 1
    assert parsed.terms[0].term == "인덱스"

    with pytest.raises(LlmOutputFormatError):
        parse_festival_output(FestivalEventType.SPEED_BINGO, "이건 JSON이 아니다")


def test_parse_isolates_malformed_item_without_dropping_valid_items():
    raw = json.dumps(
        {
            "terms": [
                "잘못된 항목",
                {"term": "트랜잭션", "definition": "논리적 작업 단위", "locator_ids": ["loc-1"]},
            ]
        },
        ensure_ascii=False,
    )
    parsed = parse_festival_output(FestivalEventType.SPEED_BINGO, raw)
    assert parsed.terms[0].is_malformed is True
    valid = validate_speed_bingo(parsed.terms, _ctx())
    assert len(valid) == 1
    assert valid[0].term == "트랜잭션"


def test_validate_speed_bingo_filters_outside_locator_and_duplicates():
    raw = json.dumps(
        {
            "terms": [
                {"term": "트랜잭션", "definition": "작업 단위", "locator_ids": ["outside"]},
                {"term": "트랜잭션", "definition": "작업 단위", "locator_ids": ["loc-1"]},
                {"term": "트랜잭션!", "definition": "중복 용어", "locator_ids": ["loc-2"]},
            ]
        },
        ensure_ascii=False,
    )
    parsed = parse_festival_output(FestivalEventType.SPEED_BINGO, raw)
    valid = validate_speed_bingo(parsed.terms, _ctx())
    assert len(valid) == 1
    assert valid[0].sources == [SourceRef(document_id="50", locator_id="loc-1", locator="p.3")]


def test_fill_speed_bingo_uses_fallback_terms_without_repeating():
    base = [
        SpeedBingoTerm(
            term="트랜잭션",
            definition="작업 단위",
            sources=[SourceRef(document_id="50", locator_id="loc-1", locator="p.3")],
        )
    ]
    fallbacks = [
        BingoFallbackTerm("트랜잭션", "중복이라 건너뜀", "50", "loc-1", "p.3"),
        BingoFallbackTerm("인덱스", "검색 속도 향상 구조", "50", "loc-2", "p.4"),
        BingoFallbackTerm("정규화", "중복 제거 분해 과정", "50", "loc-2", "p.4"),
    ]
    filled = fill_speed_bingo(base, fallbacks, target=9)
    assert len(filled) == 3
    assert [t.term for t in filled] == ["트랜잭션", "인덱스", "정규화"]
    assert fill_speed_bingo([], [], target=9) == []


def test_fill_speed_bingo_caps_at_target_when_fallbacks_are_sufficient():
    base = [
        SpeedBingoTerm(
            term="트랜잭션",
            definition="작업 단위",
            sources=[SourceRef(document_id="50", locator_id="loc-1", locator="p.3")],
        )
    ]
    fallbacks = [
        BingoFallbackTerm(f"보충용어{i}", f"설명 {i}", "50", "loc-1", "p.3")
        for i in range(1, 11)
    ]
    filled = fill_speed_bingo(base, fallbacks, target=9)
    assert len(filled) == 9
    assert len({t.term for t in filled}) == 9


def test_validate_and_fill_pinpoint_enforces_structure():
    raw = json.dumps(
        {
            "problems": [
                {
                    # 문장 2개뿐 → 탈락
                    "sentences": [{"sentence_id": "s-1", "text": "하나"}, {"sentence_id": "s-2", "text": "둘"}],
                    "wrong_sentence_id": "s-2",
                    "evidences": [{"evidence_id": "ev-1", "excerpt": "근거", "locator_ids": ["loc-1"]}],
                    "correct_evidence_id": "ev-1",
                    "explanation": "해설",
                },
                {
                    # 정상 문제 1개
                    "sentences": [
                        {"sentence_id": "s-1", "text": "참 문장 1"},
                        {"sentence_id": "s-2", "text": "항상 예외 없이 적용된다."},
                        {"sentence_id": "s-3", "text": "참 문장 2"},
                    ],
                    "wrong_sentence_id": "s-2",
                    "evidences": [
                        {"evidence_id": "ev-1", "excerpt": "예외 조건이 존재한다.", "locator_ids": ["loc-1"]},
                        {"evidence_id": "ev-2", "excerpt": "근거 없음", "locator_ids": ["missing"]},
                    ],
                    "correct_evidence_id": "ev-1",
                    "explanation": "예외 조건이 있으므로 거짓이다.",
                },
            ]
        },
        ensure_ascii=False,
    )
    parsed = parse_festival_output(FestivalEventType.PINPOINT, raw)
    valid = validate_pinpoint(parsed.problems, _ctx())
    assert len(valid) == 1
    assert len(valid[0].evidences) == 1
    filled = fill_pinpoint(valid, target=3)
    assert len(filled) == 3
    assert fill_pinpoint([], target=3) == []


def test_validate_and_fill_speed_bell_balances_match_and_mismatch():
    raw = json.dumps(
        {
            "pairs": [
                {"question": "Q1", "answer": "A1", "is_match": True, "locator_ids": ["loc-1"]},
                # 동일 질문·정답인데 is_match만 다른 모순 쌍 → 차단되어야 함
                {"question": "Q1", "answer": "A1", "is_match": False, "locator_ids": ["loc-1"]},
                {"question": "Q2", "answer": "A2", "is_match": False, "locator_ids": ["loc-2"]},
                {"question": "Q3", "answer": "A3", "is_match": None, "locator_ids": ["loc-1"]},
            ]
        },
        ensure_ascii=False,
    )
    parsed = parse_festival_output(FestivalEventType.SPEED_BELL, raw)
    valid = validate_speed_bell(parsed.pairs, _ctx())
    assert len(valid) == 2
    assert [(p.question, p.is_match) for p in valid] == [("Q1", True), ("Q2", False)]

    filled = fill_speed_bell(valid, target_total=10, target_match=5)
    assert len(filled) == 10
    assert sum(1 for p in filled if p.is_match) == 5
    assert sum(1 for p in filled if not p.is_match) == 5

    only_match = [SpeedBellPair(question="Q", answer="A", is_match=True, sources=valid[0].sources)]
    assert fill_speed_bell(only_match, target_total=10, target_match=5) == []


def test_validate_and_fill_word_puzzle_requires_distinct_answer_chips():
    raw = json.dumps(
        {
            "problems": [
                {
                    # 빈칸 표식 누락 → 탈락
                    "template": "빈칸이 없는 일반 문장이다.",
                    "chips": [{"chip_id": "c-1", "text": "A"}, {"chip_id": "c-2", "text": "B"}],
                    "correct_blank1_chip_id": "c-1",
                    "correct_blank2_chip_id": "c-2",
                    "locator_ids": ["loc-1"],
                },
                {
                    # 두 빈칸 정답이 같음 → 탈락
                    "template": "[빈칸1]과 [빈칸2]",
                    "chips": [{"chip_id": "c-1", "text": "A"}, {"chip_id": "c-2", "text": "B"}],
                    "correct_blank1_chip_id": "c-1",
                    "correct_blank2_chip_id": "c-1",
                    "locator_ids": ["loc-1"],
                },
                {
                    "template": "[빈칸1]은 [빈칸2]을 통해 일어난다.",
                    "chips": [
                        {"chip_id": "c-1", "text": "광합성"},
                        {"chip_id": "c-2", "text": "엽록체"},
                        {"chip_id": "c-3", "text": "미토콘드리아"},
                    ],
                    "correct_blank1_chip_id": "c-1",
                    "correct_blank2_chip_id": "c-2",
                    "locator_ids": ["loc-1"],
                },
            ]
        },
        ensure_ascii=False,
    )
    parsed = parse_festival_output(FestivalEventType.WORD_PUZZLE, raw)
    valid = validate_word_puzzle(parsed.problems, _ctx())
    assert len(valid) == 1
    filled = fill_word_puzzle(valid, target=3)
    assert len(filled) == 3
    assert fill_word_puzzle([], target=3) == []
