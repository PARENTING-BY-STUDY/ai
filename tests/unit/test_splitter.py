"""AI-API-001 · 청크 분할 단위 테스트 (외부 호출 없음)"""

from app.chunking.splitter import CHUNK_SIZE, split_source_texts
from app.loaders.source_text import SourceLocator, SourceText


def page(page_no: int, text: str) -> SourceText:
    """테스트용 쪽 텍스트를 만든다."""
    return SourceText(text=text, locator=SourceLocator(page_no=page_no))


def long_text(word_count: int) -> str:
    """번호가 붙은 단어를 이어 긴 텍스트를 만든다. 번호로 겹침 위치를 확인한다."""
    return " ".join(f"문장{i:03d}" for i in range(word_count))


# ---------- 정상 (4개) ----------

def test_keep_short_page_as_one_chunk():
    # 정상 1: 800자보다 짧은 쪽은 자르지 않는다.
    assert split_source_texts([page(1, "고려는 918년에 세워졌다.")]) == [
        page(1, "고려는 918년에 세워졌다.")
    ]


def test_split_long_page_within_chunk_size():
    # 정상 2: 800자를 넘는 쪽은 여러 청크로 나뉘고, 모두 같은 쪽 번호를 가진다.
    chunks = split_source_texts([page(1, long_text(300))])
    assert len(chunks) > 1
    assert all(len(chunk.text) <= CHUNK_SIZE for chunk in chunks)
    assert all(chunk.locator.page_no == 1 for chunk in chunks)


def test_not_merge_pages_and_keep_order():
    # 정상 3: 쪽끼리는 합치지 않고, 원문 순서대로 반환한다.
    chunks = split_source_texts([page(1, "고려"), page(3, "조선")])
    assert [(chunk.locator.page_no, chunk.text) for chunk in chunks] == [(1, "고려"), (3, "조선")]


def test_overlap_between_chunks():
    # 정상 4: 겹침 때문에 앞 청크의 마지막 단어가 다음 청크에도 나온다.
    chunks = split_source_texts([page(1, long_text(300))])
    for before, after in zip(chunks, chunks[1:]):
        assert before.text.split()[-1] in after.text.split()