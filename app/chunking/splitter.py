"""AI-API-001 · 원문 텍스트를 청크로 분할"""

from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.loaders.source_text import SourceText

# 청크 최대 글자 수. 문맥을 우선시하여 크게 잡는다.
CHUNK_SIZE = 800
# 앞 청크 끝을 다음 청크 앞에 다시 넣는 최대 글자 수. 잘린 문장을 잇는다.
CHUNK_OVERLAP = 120

# 문단 → 줄 → 공백 → 글자 순서로 자른다.
_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
)


def split_source_texts(sources: list[SourceText]) -> list[SourceText]:
    """원문 텍스트를 청크로 나눠 원문 순서대로 반환한다.

    위치(PDF는 쪽)마다 따로 잘라 한 청크가 두 위치에 걸치지 않는다.
    청크도 텍스트와 위치의 묶음이기에 SourceText로 반환
    """
    chunks = []
    for source in sources:
        for chunk_text in _splitter.split_text(source.text):
            # 잘린 청크마다 원래 위치를 붙인다.
            chunks.append(SourceText(text=chunk_text, locator=source.locator))
    return chunks