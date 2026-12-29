"""AI-API-001 · PDF 원문을 쪽별 텍스트로 추출"""

import unicodedata
from io import BytesIO

from pypdf import PdfReader
from pypdf.errors import FileNotDecryptedError

from app.loaders.source_text import (
    DAMAGED_MESSAGE,
    ENCRYPTED_MESSAGE,
    NO_TEXT_MESSAGE,
    SourceLocator,
    SourceText,
    UnreadableSourceError,
)

# 쪽별 깨진 글자 허용 비율 (10%)
MAX_BROKEN_RATIO = 0.1

def load_pdf(data: bytes) -> list[SourceText]:
    """PDF에서 텍스트가 있는 쪽만 원문 순서대로 반환한다.

    동기 함수라서 서버가 멈추지 않도록 asyncio.to_thread로 호출한다.
    읽을 수 없는 파일일 시 UnreadableSourceError를 발생시킨다.
    """
    try:
        reader = PdfReader(BytesIO(data))
        texts = []
        # 빈 쪽을 빼도 번호는 원래 쪽 그대로 유지한다. (DOC-002 S1)
        for page_no, page in enumerate(reader.pages, start=1):
            text = _clean_text(page.extract_text())
            # 텍스트가 없는 쪽은 제외하고, OCR은 지원하지 않는다.
            if text:
                texts.append(SourceText(text=text, locator=SourceLocator(page_no=page_no)))
    except FileNotDecryptedError as exc:
        # PDF에 암호가 걸려 있을 경우
        raise UnreadableSourceError(ENCRYPTED_MESSAGE) from exc
    except Exception as exc:
        # 빈 파일이나 손상된 파일일 경우
        raise UnreadableSourceError(DAMAGED_MESSAGE) from exc

    # 모든 쪽에 텍스트가 없을 경우 (스캔본 등)
    if not texts:
        raise UnreadableSourceError(NO_TEXT_MESSAGE)
    return texts


def _clean_text(text: str) -> str:
    """원문 모양은 유지하고, 저장과 검색을 방해하는 것만 정리한다."""
    # DB는 널 문자(\x00)를 저장할 수 없다.
    text = text.replace("\x00", "")
    # 깨진 글자 제거
    cleaned = text.encode("utf-8", "ignore").decode("utf-8").replace("\ufffd", "")
    # 허용 비율 초과 시 쪽 전체 제외
    if len(text) - len(cleaned) > len(text) * MAX_BROKEN_RATIO:
        return ""
    # 나뉜 한글 자음·모음 합치기(검색용)
    text = unicodedata.normalize("NFC", cleaned)
    return text.strip()