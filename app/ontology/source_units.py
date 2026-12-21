"""AI-API-002 · 원 단원(SourceUnit) 구성

원 단원은 자료에 원래 있던 단원·장·절이다. 원문 위치(tbl_source_locator의 쪽·줄·문단)와는 다르다.
한 단원은 원문 순서대로 이어진 청크 묶음이며, 분할·통합 후보(unit_candidates.py)의 대상이 된다.

경계는 아래 순서로 정한다.
1. 원문 위치에 제목(heading)이 있으면 같은 제목이 이어지는 청크를 한 단원으로 묶는다. 모델은 쓰지 않는다.
2. 제목이 없으면(현재 PDF) 개념 추출 모델이 표시한 sections의 시작 청크를 경계로 쓴다.
   모델이 지어낸 제목을 막기 위해, 시작 청크에 그 제목 줄(줄 전체가 제목이거나 제목 뒤에 공백)이 있을 때만
   경계로 인정한다. 공백·전각 차이와 대소문자는 무시한다. 제목이 비었거나 글자 없이 번호·기호뿐이어도 인정하지 않는다.
3. 경계를 하나도 찾지 못하면 자료 전체를 한 단원으로 두고 boundary_uncertain으로 표시한다.

boundary_uncertain은 경계를 하나도 찾지 못했을 때와, 검증에 실패한 모델 경계가 단원 안에 있을 때
(그 자리에서 실제로 단원이 바뀌었을 수 있음) 표시한다.
첫 경계 앞의 내용은 "제목 없음 N" 단원으로 두고 title_missing으로, 같은 제목이 떨어진 곳에서 다시 나오면
합치지 않고 각각 duplicate_title로 표시한다. 최종 소주제 구성은 Spring이 확정한다(DOC-API-013).
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.ontology.concept_graph import concept_key
from app.repositories.chunk_repository import SourceChunk
from app.schemas.concept import LlmSection

# 제목이 너무 길면 본문 문단을 제목으로 잘못 표시한 경우가 많다. 저장 부담을 줄이려고 자른다.
MAX_TITLE_LENGTH = 200


@dataclass(frozen=True)
class SourceUnit:
    """원 단원 하나. key는 자료 안에서 유일한 "unit-1" 형식이고 order는 1부터 센다."""

    key: str
    order: int
    title: str
    chunk_ids: tuple[str, ...]  # 원문 순서. 모든 청크는 정확히 한 단원에 속한다.
    title_missing: bool = False
    duplicate_title: bool = False
    boundary_uncertain: bool = False
    # 이 단원에 배정된 개념 키(학습 순서). 개념 배정 전에는 비어 있다. (unit_candidates.py)
    concept_keys: tuple[str, ...] = ()


def _normalize(text: str) -> str:
    """전각·반각(NFKC)을 맞추고 연속 공백을 한 칸으로 줄인다."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip()


def _clean_title(title: str | None) -> str:
    return _normalize(title)[:MAX_TITLE_LENGTH] if title else ""


def _heading_starts(chunks: Sequence[SourceChunk]) -> dict[int, str]:
    """원문 위치의 제목이 바뀌는 청크 위치와 제목. 제목이 없는 청크는 앞 단원에 이어 붙인다."""
    starts: dict[int, str] = {}
    previous = None
    for index, chunk in enumerate(chunks):
        title = _clean_title(chunk.heading)
        if title and title != previous:
            starts[index] = title
            previous = title
    return starts


def _compact(text: str) -> str:
    """제목 대조용. 전각·반각(NFKC)과 대소문자를 맞추고 공백을 모두 지운다."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()


def _title_in_chunk(title: str, content: str) -> bool:
    """시작 청크에 제목 줄이 실제로 있는지 본다.

    줄 전체가 제목이면 공백 차이를 무시한다. 본문과 한 줄로 합쳐진 경우는
    '1. 광합성', '제2장'처럼 단원 번호가 있는 제목만 허용한다.
    """
    key = _compact(title)
    # "1."이나 "-"처럼 글자 없는 제목은 여러 줄과 우연히 맞을 수 있어 인정하지 않는다.
    if not any(character.isalpha() for character in key):
        return False
    heading = _normalize(title).casefold()
    numbered = re.match(r"^(?:\d+[.)]|(?:제\s*)?\d+\s*(?:장|절|단원)\b)", heading)
    for line in content.splitlines():
        text = _normalize(line).casefold()
        if _compact(line) == key or (numbered and text.startswith(heading + " ")):
            return True
    return False


def _section_starts(
    chunks: Sequence[SourceChunk], sections: Iterable[LlmSection]
) -> tuple[dict[int, str], set[int]]:
    """모델이 표시한 시작 청크를 원문 순서 위치로 바꾼다.

    반환값은 (인정한 경계 위치와 제목, 검증 실패 또는 제목 충돌 위치)다. 없는 청크 ID는 무시한다.
    """
    position = {chunk.chunk_id: index for index, chunk in enumerate(chunks)}
    starts: dict[int, str] = {}
    rejected: set[int] = set()
    for section in sections:
        index = position.get(section.start_chunk_id.strip())
        if index is None:
            continue
        if index in starts:
            # 청크를 둘로 나눌 수 없으므로 첫 제목은 유지하고 서로 다른 실제 제목이면 표시한다.
            if (_compact(starts[index]) != _compact(_clean_title(section.title))
                    and _title_in_chunk(section.title, chunks[index].content)):
                rejected.add(index)
            continue
        # 길이 제한으로 자르기 전의 제목으로 원문을 대조한다.
        if _title_in_chunk(section.title, chunks[index].content):
            starts[index] = _clean_title(section.title)
            rejected.discard(index)
        else:
            rejected.add(index)
    # 바로 앞 단원과 제목이 같으면 묶음이 바뀌면서 다시 표시한 것으로 보고 이어 붙인다.
    merged: dict[int, str] = {}
    previous = None
    for index in sorted(starts):
        title = starts[index]
        if title and previous is not None and concept_key(title) == concept_key(previous):
            continue
        merged[index] = title
        previous = title
    return merged, rejected


def build_source_units(chunks: Sequence[SourceChunk], sections: Iterable[LlmSection] = ()) -> tuple[SourceUnit, ...]:
    """원문 순서의 청크와 모델이 표시한 경계로 원 단원 목록을 만든다. 청크가 없으면 빈 목록이다."""
    if not chunks:
        return ()
    starts = _heading_starts(chunks)
    rejected: set[int] = set()
    if not starts:
        starts, rejected = _section_starts(chunks, sections)
    uncertain = not starts
    # 첫 경계 앞의 청크(표지·머리말 등)도 단원 하나로 남긴다. 제목은 없다.
    starts.setdefault(0, "")

    boundaries = sorted(starts)
    titles = [starts[index] for index in boundaries]
    counts = Counter(concept_key(title) for title in titles if title)
    units = []
    for order, begin in enumerate(boundaries, start=1):
        end = boundaries[order] if order < len(boundaries) else len(chunks)
        title = starts[begin]
        units.append(SourceUnit(
            key=f"unit-{order}",
            order=order,
            title=title or f"제목 없음 {order}",
            chunk_ids=tuple(chunk.chunk_id for chunk in chunks[begin:end]),
            title_missing=not title,
            duplicate_title=bool(title) and counts[concept_key(title)] > 1,
            # 시작 청크 안에서도 여러 단원의 제목이 함께 발견될 수 있다.
            boundary_uncertain=uncertain or any(begin <= index < end for index in rejected),
        ))
    return tuple(units)
