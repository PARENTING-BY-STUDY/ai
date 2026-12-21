"""AI-API-002 · 단원 분할·통합 후보 계산

원 단원의 분량(배정된 핵심 개념 수)과 개념 사이 선행 관계로 후보를 만든다. 모델을 호출하지 않는다.
후보는 제안일 뿐이며, Spring이 소주제당 핵심 개념 2~4개 기준과 선행 순서로 최종 확정한다(DOC-API-013).

- 개념 배정: 근거 청크가 가장 많이 속한 단원에 배정한다. 동률이면 앞 단원이다.
- SPLIT: 개념이 4개를 넘는 단원을 선행 순서·원문 순서를 지키며 2~4개씩 나눈다. 나눈 조각마다 후보 1개다.
- MERGE: 개념이 2개 미만인 단원이 남지 않도록 인접 단원을 합치는 구성을 고른다(합계 4개 이하).
  그대로 둔 인접 단원 두 개가 선행 관계로 이어지고 합쳐도 4개 이하면 통합안을 따로 낸다.
- 개념이 없는 단원(표지·목차 등)은 후보에 넣지 않고 인접 판단에서도 건너뛴다.
- 해당하는 단원이 없으면 후보도 없다. 이때 Spring은 원 단원을 그대로 소주제로 쓴다.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from app.ontology.concept_graph import ConceptNode, ConceptRelation, RelationType
from app.ontology.source_units import SourceUnit

# 소주제당 핵심 개념 수 기준. (DOC-API-013)
MIN_CONCEPTS = 2
MAX_CONCEPTS = 4


class CandidateKind(StrEnum):
    SPLIT = "SPLIT"
    MERGE = "MERGE"


class CandidateReason(StrEnum):
    # 개념이 4개를 넘어 나눈다.
    CONCEPT_OVERFLOW = "CONCEPT_OVERFLOW"
    # 개념이 2개 미만인 단원이 있어 합친다.
    CONCEPT_SHORTAGE = "CONCEPT_SHORTAGE"
    # 분량은 충분하지만 인접 단원과 선행 관계로 이어져 합쳐도 4개 이하다.
    PREREQUISITE_LINK = "PREREQUISITE_LINK"


_REASONS = {
    CandidateReason.CONCEPT_OVERFLOW: "핵심 개념 {count}개로 소주제 기준(2~4개)을 넘어 {parts}개로 나누는 안입니다.",
    CandidateReason.CONCEPT_SHORTAGE: "핵심 개념이 2개 미만인 단원이 있어 인접 단원과 합치는 안입니다.",
    CandidateReason.PREREQUISITE_LINK: "인접 단원 사이에 선행 관계가 있고 합쳐도 핵심 개념이 4개 이하인 안입니다.",
}


@dataclass(frozen=True)
class UnitCandidate:
    """분할·통합 후보 하나. 후보 1개가 제안하는 소주제 1개다."""

    key: str  # 자료 안에서 유일한 "candidate-1" 형식
    order: int  # 1부터. 원문 순서
    kind: CandidateKind
    reason_code: CandidateReason
    reason: str
    unit_keys: tuple[str, ...]  # 대상 원 단원. SPLIT은 1개, MERGE는 2개 이상
    concept_keys: tuple[str, ...]  # 덮는 개념(학습 순서)
    chunk_ids: tuple[str, ...]  # 덮는 개념의 근거 중 대상 단원 안의 청크
    part: int = 1  # SPLIT 조각 번호. MERGE는 1
    part_count: int = 1  # 같은 단원을 나눈 조각 수. MERGE는 1


@dataclass(frozen=True)
class UnitAnalysis:
    units: tuple[SourceUnit, ...]  # concept_keys를 채운 원 단원
    candidates: tuple[UnitCandidate, ...]


def _assign_concepts(units: Sequence[SourceUnit], concepts: Sequence[ConceptNode]) -> dict[str, list[ConceptNode]]:
    unit_of_chunk = {chunk: unit.key for unit in units for chunk in unit.chunk_ids}
    order = {unit.key: unit.order for unit in units}
    assigned: dict[str, list[ConceptNode]] = {unit.key: [] for unit in units}
    for concept in concepts:
        votes: dict[str, int] = {}
        for chunk in concept.chunk_ids:
            if chunk in unit_of_chunk:
                votes[unit_of_chunk[chunk]] = votes.get(unit_of_chunk[chunk], 0) + 1
        if votes:
            best = min(votes, key=lambda key: (-votes[key], order[key]))
            assigned[best].append(concept)
    return assigned


def _learning_order(
    concepts: Sequence[ConceptNode], prerequisites: set[tuple[str, str]], position: dict[str, int]
) -> list[ConceptNode]:
    """선행 개념이 먼저 오게 정렬한다. 순서가 자유로우면 원문에 먼저 나온 개념이 앞이다."""

    def first_seen(concept: ConceptNode) -> int:
        return min((position.get(chunk, len(position)) for chunk in concept.chunk_ids), default=len(position))

    remaining = sorted(concepts, key=lambda c: (first_seen(c), c.key))
    keys = {concept.key for concept in remaining}
    edges = {(a, b) for a, b in prerequisites if a in keys and b in keys}
    ordered: list[ConceptNode] = []
    while remaining:
        placed = {concept.key for concept in ordered}
        ready = next(
            (c for c in remaining if all(a in placed for a, b in edges if b == c.key)),
            # 세 개 이상이 순환하면 선행 순서를 지킬 수 없으므로 원문 순서로 하나를 꺼낸다.
            remaining[0],
        )
        ordered.append(ready)
        remaining.remove(ready)
    return ordered


def _split_sizes(count: int) -> list[int]:
    """count개를 2~4개씩 최대한 고르게 나눈다. 예: 5 → [3, 2], 9 → [3, 3, 3]"""
    parts = math.ceil(count / MAX_CONCEPTS)
    base, extra = divmod(count, parts)
    return [base + 1 if index < extra else base for index in range(parts)]


def _shortage_groups(sizes: Sequence[int]) -> list[tuple[int, int]]:
    """연속한 단원(개념 수 1~4)을 통합 묶음으로 나눈다. 반환값은 (시작, 끝) 위치 목록이다.

    1) 개념이 2개 미만으로 남는 묶음 수, 2) 합치는 단원 수가 가장 적은 구성을 고른다.
    여러 단원을 묶는 경우는 개념이 2개 미만인 단원이 들어 있을 때만 허용하고, 합계는 4개 이하로 제한한다.
    예: [3, 1, 1]은 앞에서부터 합치면 [4, 1]이 되어 1개짜리가 남지만, 여기서는 [3], [1, 1]을 고른다.
    """
    count = len(sizes)
    # best[i]는 앞 i개 단원을 나눈 가장 좋은 구성의 (부족 묶음 수, 합친 단원 수)와 마지막 묶음 시작 위치다.
    best: list[tuple[tuple[int, int], int] | None] = [((0, 0), 0)] + [None] * count
    for end in range(1, count + 1):
        for begin in range(end - 1, -1, -1):
            group = sizes[begin:end]
            if sum(group) > MAX_CONCEPTS:
                break
            if len(group) > 1 and min(group) >= MIN_CONCEPTS:
                continue
            previous = best[begin]
            if previous is None:
                continue
            (short, merged), _ = previous
            cost = (short + (sum(group) < MIN_CONCEPTS), merged + len(group) - 1)
            # 비용이 같으면 먼저 찾은(뒤쪽 묶음이 짧은) 구성을 유지해 결과를 항상 같게 한다.
            if best[end] is None or cost < best[end][0]:
                best[end] = (cost, begin)
    groups = []
    end = count
    while end > 0:
        begin = best[end][1]
        groups.append((begin, end))
        end = begin
    return groups[::-1]


def analyze_units(
    units: Sequence[SourceUnit],
    concepts: Sequence[ConceptNode],
    relations: Sequence[ConceptRelation],
) -> UnitAnalysis:
    """원 단원에 개념을 배정하고 분할·통합 후보를 만든다."""
    position = {chunk: index for index, chunk in enumerate(c for unit in units for c in unit.chunk_ids)}
    prerequisites = {(r.source, r.target) for r in relations if r.type is RelationType.PREREQUISITE}
    assigned = _assign_concepts(units, concepts)
    ordered = {key: _learning_order(nodes, prerequisites, position) for key, nodes in assigned.items()}
    units = tuple(replace(unit, concept_keys=tuple(c.key for c in ordered[unit.key])) for unit in units)

    drafts: list[tuple[CandidateKind, CandidateReason, list[SourceUnit], list[ConceptNode], int, int]] = []

    # ---------- SPLIT ----------
    for unit in units:
        nodes = ordered[unit.key]
        if len(nodes) > MAX_CONCEPTS:
            sizes = _split_sizes(len(nodes))
            start = 0
            for part, size in enumerate(sizes, start=1):
                drafts.append((CandidateKind.SPLIT, CandidateReason.CONCEPT_OVERFLOW,
                               [unit], nodes[start:start + size], part, len(sizes)))
                start += size

    # ---------- MERGE ----------
    # 개념이 있는 단원만 원문 순서로 본다. 나눌 단원(4개 초과)을 만나면 통합 구간이 끊긴다.
    segments: list[list[SourceUnit]] = [[]]
    for unit in units:
        size = len(ordered[unit.key])
        if size > MAX_CONCEPTS:
            segments.append([])
        elif size:
            segments[-1].append(unit)

    def linked(left: list[SourceUnit], right: list[SourceUnit]) -> bool:
        before = {c.key for unit in left for c in ordered[unit.key]}
        after = {c.key for unit in right for c in ordered[unit.key]}
        return any((a in before and b in after) or (a in after and b in before) for a, b in prerequisites)

    def add_merge(group: list[SourceUnit], reason: CandidateReason) -> None:
        nodes = [c for unit in group for c in ordered[unit.key]]
        drafts.append((CandidateKind.MERGE, reason, list(group),
                       _learning_order(nodes, prerequisites, position), 1, 1))

    for segment in segments:
        groups = _shortage_groups([len(ordered[unit.key]) for unit in segment])
        grouped = [segment[begin:end] for begin, end in groups]
        # 1차: 개념 부족을 없애는 통합. 원 단원 그대로 둘 수 있으면 합치지 않는다.
        for group in grouped:
            if len(group) > 1:
                add_merge(group, CandidateReason.CONCEPT_SHORTAGE)
        # 2차: 그대로 둔 인접 단원끼리 선행 관계로 이어지고 합쳐도 4개 이하면 통합안을 낸다.
        index = 0
        while index + 1 < len(grouped):
            left, right = grouped[index], grouped[index + 1]
            total = sum(len(ordered[unit.key]) for unit in left + right)
            if len(left) == 1 and len(right) == 1 and total <= MAX_CONCEPTS and linked(left, right):
                add_merge(left + right, CandidateReason.PREREQUISITE_LINK)
                index += 2
            else:
                index += 1

    # ---------- 정리 ----------
    unit_order = {unit.key: unit.order for unit in units}
    drafts.sort(key=lambda d: (unit_order[d[2][0].key], d[4]))
    candidates = []
    for order, (kind, reason, targets, nodes, part, part_count) in enumerate(drafts, start=1):
        allowed = {chunk for unit in targets for chunk in unit.chunk_ids}
        chunks = dict.fromkeys(chunk for c in nodes for chunk in c.chunk_ids if chunk in allowed)
        candidates.append(UnitCandidate(
            key=f"candidate-{order}",
            order=order,
            kind=kind,
            reason_code=reason,
            reason=_REASONS[reason].format(count=len(ordered[targets[0].key]), parts=part_count),
            unit_keys=tuple(unit.key for unit in targets),
            concept_keys=tuple(c.key for c in nodes),
            chunk_ids=tuple(sorted(chunks, key=lambda chunk: position[chunk])),
            part=part,
            part_count=part_count,
        ))
    return UnitAnalysis(units=units, candidates=tuple(candidates))
