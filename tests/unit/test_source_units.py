"""AI-API-002 · 원 단원 구성 테스트 (모델·DB 없이 순수 함수만 검증)"""

import pytest

from app.ontology.source_units import MAX_TITLE_LENGTH, build_source_units
from app.repositories.chunk_repository import SourceChunk
from app.schemas.concept import LlmExtractionOutput, LlmSection


def _chunks(*ids, texts=None, headings=None):
    """청크 ID 목록으로 청크를 만든다. texts에 없는 청크는 제목 줄이 없는 본문이다."""
    texts, headings = texts or {}, headings or {}
    return [SourceChunk(i, texts.get(i, f"본문 {i}"), headings.get(i)) for i in ids]


def _section(title, start):
    return LlmSection(title=title, start_chunk_id=start)


def test_no_chunks_gives_no_units():
    assert build_source_units([], [_section("1장", "1")]) == ()


def test_no_boundary_makes_one_uncertain_unit_without_title():
    unit, = build_source_units(_chunks("1", "2", "3"))
    assert unit.key == "unit-1" and unit.chunk_ids == ("1", "2", "3")
    assert unit.title == "제목 없음 1" and unit.title_missing and unit.boundary_uncertain


def test_model_sections_split_units_in_source_order():
    chunks = _chunks("1", "2", "3", "4", texts={"1": "1. 광합성\n본문", "3": "2. 호흡\n본문"})
    first, second = build_source_units(chunks, [_section("2. 호흡", "3"), _section("1. 광합성", "1")])
    assert (first.title, first.chunk_ids, first.order) == ("1. 광합성", ("1", "2"), 1)
    assert (second.title, second.chunk_ids, second.order) == ("2. 호흡", ("3", "4"), 2)
    assert not first.boundary_uncertain and not first.title_missing


def test_content_before_first_title_stays_as_untitled_unit():
    chunks = _chunks("1", "2", "3", texts={"2": "1장\n본문"})
    intro, chapter = build_source_units(chunks, [_section("1장", "2")])
    assert intro.chunk_ids == ("1",) and intro.title_missing and intro.title == "제목 없음 1"
    assert chapter.chunk_ids == ("2", "3") and chapter.title == "1장"
    assert not intro.boundary_uncertain and not chapter.boundary_uncertain


def test_unknown_or_blank_start_chunk_is_ignored():
    unit, = build_source_units(_chunks("1", "2"), [_section("밖", "99"), _section("빈", " ")])
    assert unit.boundary_uncertain and unit.chunk_ids == ("1", "2")


@pytest.mark.parametrize(("title", "text"), [
    ("3. 지어낸 제목", "본문만 있다"),  # 원문에 없는 제목
    ("2. 호흡", "앞에서 본 2. 호흡을 다시 정리한다"),  # 본문 중간 언급
    ("광합성", "광합성은 빛을 이용한다"),  # 문장 첫 단어와 같은 제목
    ("광합성", "광합성 과정은 여러 단계로 이루어진다."),
    ("광합성 과정", "광합성 과정 중 빛이 필요하다."),
    ("", "제목 없음"),  # 빈 제목
    ("2.", "2. 호흡"),  # 글자 없는 번호
])
def test_title_not_found_as_heading_line_is_rejected_and_marks_unit_uncertain(title, text):
    chunks = _chunks("1", "2", "3", texts={"1": "1장\n본문", "2": text})
    unit, = build_source_units(chunks, [_section("1장", "1"), _section(title, "2")])
    assert unit.chunk_ids == ("1", "2", "3") and unit.title == "1장"
    assert unit.boundary_uncertain


def test_rejected_boundary_marks_only_unit_that_contains_it():
    chunks = _chunks("1", "2", "3", "4", texts={"1": "1장\n본문", "3": "2장\n본문"})
    first, second = build_source_units(chunks, [_section("1장", "1"), _section("2장", "3"), _section("가짜", "4")])
    assert (first.boundary_uncertain, second.boundary_uncertain) == (False, True)


def test_all_boundaries_rejected_falls_back_to_one_uncertain_unit():
    unit, = build_source_units(_chunks("1", "2"), [_section("1장", "1"), _section("2장", "2")])
    assert unit.boundary_uncertain and unit.title_missing and unit.chunk_ids == ("1", "2")


@pytest.mark.parametrize("line", ["1.광합성", "１. 광합성", "1.  광합성  빛을 이용한다", "1. 광합성"])
def test_heading_line_matches_ignoring_spacing_width_and_trailing_text(line):
    chunks = _chunks("1", "2", texts={"2": f"앞 단원 끝\n{line}\n본문"})
    _, chapter = build_source_units(chunks, [_section("1. 광합성", "2")])
    assert chapter.title == "1. 광합성" and not chapter.boundary_uncertain


@pytest.mark.parametrize(("title", "line"), [
    ("광합성", "광합성\n광합성 과정은 여러 단계로 이루어진다."),
    ("제2장", "제2장 광합성의 원리"),
])
def test_standalone_title_or_numbered_heading_is_accepted(title, line):
    chunks = _chunks("1", "2", texts={"2": line})
    _, chapter = build_source_units(chunks, [_section(title, "2")])
    assert chapter.title == title and not chapter.boundary_uncertain


def test_valid_section_after_rejected_one_on_same_chunk_is_used():
    chunks = _chunks("1", "2", texts={"2": "2장\n본문"})
    _, chapter = build_source_units(chunks, [_section("가짜", "2"), _section("2장", "2")])
    assert chapter.title == "2장" and not chapter.boundary_uncertain


@pytest.mark.parametrize(("second_title", "uncertain"), [
    ("2장", True),
    ("１장", False),
    ("없는 제목", False),
])
def test_titles_in_one_chunk_preserve_first_and_flag_only_real_conflicts(second_title, uncertain):
    chunks = _chunks("1", "2", texts={"1": "1장\n본문\n2장\n본문", "2": "3장\n본문"})
    sections = [_section("1장", "1"), _section(second_title, "1"), _section("3장", "2")]
    first, last = build_source_units(chunks, sections)
    assert first.title == "1장" and first.chunk_ids == ("1",)
    assert first.boundary_uncertain is uncertain
    assert last.chunk_ids == ("2",) and not last.boundary_uncertain


def test_repeated_adjacent_title_is_treated_as_continuation():
    # 묶음이 바뀌며 같은 제목을 다시 표시하면 단원을 나누지 않는다.
    chunks = _chunks("1", "2", "3", texts={"1": "1장\n본문", "3": "1장 \n이어지는 본문"})
    unit, = build_source_units(chunks, [_section("1장", "1"), _section(" 1장 ", "3")])
    assert unit.chunk_ids == ("1", "2", "3") and not unit.duplicate_title and not unit.boundary_uncertain


def test_duplicate_title_far_apart_stays_separate_and_marked():
    texts = {"1": "연습 문제\n1번", "2": "2장\n본문", "3": "연습 문제\n2번"}
    sections = [_section("연습 문제", "1"), _section("2장", "2"), _section("연습 문제", "3")]
    units = build_source_units(_chunks("1", "2", "3", texts=texts), sections)
    assert [u.key for u in units] == ["unit-1", "unit-2", "unit-3"]
    assert [u.duplicate_title for u in units] == [True, False, True]


def test_long_title_is_cut_after_verification():
    title = "가" * 500
    chunks = _chunks("1", "2", texts={"2": f"{title}\n본문"})
    units = build_source_units(chunks, [_section(title, "2"), _section("나", "2")])
    assert units[1].title == "가" * MAX_TITLE_LENGTH


def test_locator_heading_wins_over_model_sections():
    chunks = _chunks("1", "2", "3", headings={"1": "광합성", "2": None, "3": "호흡"})
    first, second = build_source_units(chunks, [_section("모델 제목", "2")])
    assert (first.title, first.chunk_ids) == ("광합성", ("1", "2"))
    assert (second.title, second.chunk_ids) == ("호흡", ("3",))
    assert not first.boundary_uncertain and not second.boundary_uncertain


def test_malformed_sections_do_not_fail_extraction_output():
    assert LlmExtractionOutput.model_validate({"sections": "제목"}).sections == []
    output = LlmExtractionOutput.model_validate(
        {"sections": ["1장", {"title": None, "start_chunk_id": 101}, {"title": "2장"}]}
    )
    assert output.sections == [_section("", "101"), _section("2장", "")]
