"""AI-API-002 · 단원 분할·통합 후보 계산 테스트 (모델·DB 없이 순수 함수만 검증)"""

from app.ontology.concept_graph import ConceptNode, ConceptRelation, RelationType
from app.ontology.source_units import SourceUnit
from app.ontology.unit_candidates import CandidateKind, CandidateReason, analyze_units


def _unit(order, *chunks):
    return SourceUnit(f"unit-{order}", order, f"{order}장", tuple(chunks))


def _concept(key, *chunks):
    return ConceptNode(key, key, "", tuple(chunks))


def _before(source, target, chunk="1"):
    return ConceptRelation(RelationType.PREREQUISITE, source, target, (chunk,))


def test_units_within_two_to_four_concepts_give_no_candidates():
    units = [_unit(1, "1"), _unit(2, "2")]
    concepts = [_concept("a", "1"), _concept("b", "1"), _concept("c", "2"), _concept("d", "2")]
    analysis = analyze_units(units, concepts, [])
    assert analysis.candidates == ()
    assert [u.concept_keys for u in analysis.units] == [("a", "b"), ("c", "d")]


def test_concept_goes_to_unit_with_most_evidence_and_earlier_unit_on_tie():
    units = [_unit(1, "1"), _unit(2, "2", "3")]
    concepts = [_concept("most", "1", "2", "3"), _concept("tie", "3", "1"), _concept("outside", "99")]
    analysis = analyze_units(units, concepts, [])
    assert [u.concept_keys for u in analysis.units] == [("tie",), ("most",)]


def test_overflow_unit_splits_into_even_parts_keeping_prerequisites_first():
    unit = _unit(1, "1", "2", "3", "4", "5")
    concepts = [_concept(k, c) for k, c in [("a", "1"), ("b", "2"), ("c", "3"), ("d", "4"), ("e", "5")]]
    # e를 먼저 알아야 a를 이해한다. 원문 순서보다 선행 관계가 우선한다.
    analysis = analyze_units([unit], concepts, [_before("e", "a", "5")])
    first, second = analysis.candidates
    assert analysis.units[0].concept_keys == ("b", "c", "d", "e", "a")
    assert (first.kind, first.reason_code, first.unit_keys) == (CandidateKind.SPLIT, CandidateReason.CONCEPT_OVERFLOW, ("unit-1",))
    assert (first.concept_keys, first.part, first.part_count) == (("b", "c", "d"), 1, 2)
    assert (second.concept_keys, second.part, second.chunk_ids) == (("e", "a"), 2, ("1", "5"))
    assert "5개" in first.reason and "2개로" in first.reason


def test_nine_concepts_split_into_three_parts_of_three():
    unit = _unit(1, *[str(i) for i in range(9)])
    concepts = [_concept(f"k{i}", str(i)) for i in range(9)]
    candidates = analyze_units([unit], concepts, []).candidates
    assert [len(c.concept_keys) for c in candidates] == [3, 3, 3]
    assert [c.key for c in candidates] == ["candidate-1", "candidate-2", "candidate-3"]


def test_small_unit_merges_with_neighbor_and_skips_empty_units():
    units = [_unit(1, "1"), _unit(2, "2"), _unit(3, "3")]  # 2장은 표지처럼 개념이 없다.
    concepts = [_concept("a", "1"), _concept("b", "3"), _concept("c", "3")]
    candidate, = analyze_units(units, concepts, []).candidates
    assert candidate.kind is CandidateKind.MERGE and candidate.reason_code is CandidateReason.CONCEPT_SHORTAGE
    assert candidate.unit_keys == ("unit-1", "unit-3") and candidate.concept_keys == ("a", "b", "c")
    assert candidate.chunk_ids == ("1", "3")


def test_prerequisite_link_merges_adequate_neighbors_only_within_limit():
    units = [_unit(1, "1"), _unit(2, "2"), _unit(3, "3")]
    concepts = [_concept(k, c) for k, c in [("a", "1"), ("b", "1"), ("c", "2"), ("d", "2"), ("e", "3"), ("f", "3")]]
    candidates = analyze_units(units, concepts, [_before("b", "c", "2"), _before("d", "e", "3")]).candidates
    # 1·2장은 합쳐 4개라 후보가 되고, 3장까지 합치면 6개라 넘는다.
    candidate, = candidates
    assert candidate.reason_code is CandidateReason.PREREQUISITE_LINK
    assert candidate.unit_keys == ("unit-1", "unit-2")


def test_no_merge_without_link_or_when_sum_exceeds_limit():
    units = [_unit(1, "1"), _unit(2, "2"), _unit(3, "3")]
    concepts = [_concept(k, c) for k, c in [("a", "1"), ("b", "1"), ("c", "1"), ("d", "1"),
                                            ("e", "2"), ("f", "3"), ("g", "3")]]
    # 1장은 4개라 1개짜리 2장과 합치면 넘고, 3장과는 선행 관계 없이 2개 이상이라 합치지 않는다.
    candidate, = analyze_units(units, concepts, []).candidates
    assert candidate.unit_keys == ("unit-2", "unit-3") and candidate.reason_code is CandidateReason.CONCEPT_SHORTAGE


def test_split_unit_breaks_merge_chain_and_candidates_follow_source_order():
    units = [_unit(1, "1"), _unit(2, "2"), _unit(3, "3")]
    concepts = [_concept("a", "1"), *[_concept(f"m{i}", "2") for i in range(5)], _concept("z", "3")]
    candidates = analyze_units(units, concepts, []).candidates
    assert [c.kind for c in candidates] == [CandidateKind.SPLIT, CandidateKind.SPLIT]
    assert [c.order for c in candidates] == [1, 2]


def test_cycle_does_not_stop_ordering():
    unit = _unit(1, "1", "2", "3")
    concepts = [_concept("a", "1"), _concept("b", "2"), _concept("c", "3")]
    relations = [_before("a", "b"), _before("b", "c"), _before("c", "a")]
    assert set(analyze_units([unit], concepts, relations).units[0].concept_keys) == {"a", "b", "c"}


def _sized(*sizes):
    """단원마다 개념 수를 정해 단원과 개념을 만든다. 예: _sized(3, 1, 1)"""
    units = [_unit(order, str(order)) for order in range(1, len(sizes) + 1)]
    concepts = [_concept(f"u{order}-{index}", str(order))
                for order, size in enumerate(sizes, start=1) for index in range(size)]
    return units, concepts


def _merges(*sizes):
    units, concepts = _sized(*sizes)
    return [c.unit_keys for c in analyze_units(units, concepts, []).candidates if c.kind is CandidateKind.MERGE]


def test_merge_avoids_leaving_single_concept_unit():
    # 앞에서부터 합치면 [3+1, 1]이 되어 1개짜리가 남는다. [3], [1+1]로 구성해야 한다.
    assert _merges(3, 1, 1) == [("unit-2", "unit-3")]


def test_merge_keeps_adequate_units_untouched_when_possible():
    assert _merges(2, 1, 2, 1) == [("unit-1", "unit-2"), ("unit-3", "unit-4")]
    assert _merges(1, 1, 2) == [("unit-1", "unit-2")]
    assert _merges(2, 2, 2) == []


def test_merge_whole_run_when_it_is_the_only_way_without_shortage():
    assert _merges(1, 2, 1) == [("unit-1", "unit-2", "unit-3")]


def test_unavoidable_single_concept_unit_is_left_for_spring():
    # 1개짜리를 어느 쪽에 붙여도 4개를 넘거나 하나가 남으면 후보로 억지 구성하지 않는다.
    assert _merges(4, 1) == []
    assert _merges(1) == []
    assert len(_merges(1, 3, 1)) == 1


def test_split_unit_separates_merge_runs():
    units, concepts = _sized(1, 5, 1, 1)
    candidates = analyze_units(units, concepts, []).candidates
    assert [(c.kind, c.unit_keys) for c in candidates] == [
        (CandidateKind.SPLIT, ("unit-2",)), (CandidateKind.SPLIT, ("unit-2",)),
        (CandidateKind.MERGE, ("unit-3", "unit-4")),
    ]


def test_merged_units_are_not_merged_again_by_prerequisite_link():
    units, concepts = _sized(1, 1, 2)
    # 1·2장은 개념 부족으로 합쳐지고, 2·3장 사이 선행 관계가 있어도 3장과 다시 합치지 않는다.
    relations = [_before("u2-0", "u3-0", "3")]
    candidates = analyze_units(units, concepts, relations).candidates
    assert [(c.reason_code, c.unit_keys) for c in candidates] == [
        (CandidateReason.CONCEPT_SHORTAGE, ("unit-1", "unit-2")),
    ]
