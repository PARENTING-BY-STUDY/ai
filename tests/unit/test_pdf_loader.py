"""AI-API-001 · PDF 원문 추출 단위 테스트 (외부 호출 없음)"""

from io import BytesIO

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.loaders.pdf_loader import _clean_text, load_pdf
from app.loaders.source_text import (
    DAMAGED_MESSAGE,
    ENCRYPTED_MESSAGE,
    NO_TEXT_MESSAGE,
    UnreadableSourceError,
)


def make_pdf(*pages: str | None, user_password: str | None = None) -> bytes:
    """테스트용 PDF 바이트를 만든다. None인 쪽은 빈 쪽이다.

    기본 글꼴에 한글이 없어 쪽 텍스트는 영문으로 넣는다.
    """
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(200, 200)
        if text:
            # 글꼴을 F1로 등록하고, 그 글꼴로 텍스트를 그린다.
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode())
            page.replace_contents(content)
    # "": 소유자 암호만 / 값: 열람 암호까지
    # RC4 사용 (AES는 cryptography 필요)
    if user_password is not None:
        writer.encrypt(user_password=user_password, owner_password="owner", algorithm="RC4-128")
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def page_texts(data: bytes) -> list[tuple[int, str]]:
    """load_pdf 결과를 (쪽 번호, 텍스트) 목록으로 바꿔 비교하기 쉽게 한다."""
    return [(item.locator.page_no, item.text) for item in load_pdf(data)]


# ---------- 정상 (2개) ----------

def test_skip_empty_page_and_keep_page_number():
    # 정상 1: 빈 2쪽은 빠지고, 3쪽은 번호 3을 유지한다. (DOC-002 S1)
    data = make_pdf("Goryeo", None, "Joseon")
    assert page_texts(data) == [(1, "Goryeo"), (3, "Joseon")]


def test_read_pdf_with_owner_password_only():
    # 정상 2: 인쇄·편집 제한(소유자 암호)만 걸린 PDF는 열 수 있기에 정상으로 읽는다.
    data = make_pdf("Goryeo", user_password="")
    assert page_texts(data) == [(1, "Goryeo")]


# ---------- 실패 (4개) ----------

@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", DAMAGED_MESSAGE),                                           # 실패 1: 빈 파일
        (b"not a pdf", DAMAGED_MESSAGE),                                  # 실패 2: 확장자만 PDF인 파일
        (make_pdf("Goryeo", user_password="secret"), ENCRYPTED_MESSAGE),  # 실패 3: 열람 암호
        (make_pdf(None, None), NO_TEXT_MESSAGE),                          # 실패 4: 모든 쪽에 텍스트 없음
    ],
    ids=["empty_bytes", "not_pdf", "user_password", "no_text"],
)
def test_reject_unreadable_pdf(data, message):
    # 원인별 문구까지 비교하여 암호 PDF가 손상으로 잘못 분류되는 것을 잡는다.
    with pytest.raises(UnreadableSourceError) as error:
        load_pdf(data)
    assert str(error.value) == message


@pytest.mark.parametrize("error", [ValueError, KeyError, RecursionError])
def test_reject_pdf_when_parser_fails(monkeypatch, error):
    # pypdf가 다른 종류의 오류를 내도 손상 파일로 처리한다.
    def fail(_):
        raise error("broken")

    monkeypatch.setattr("app.loaders.pdf_loader.PdfReader", fail)
    with pytest.raises(UnreadableSourceError) as raised:
        load_pdf(b"%PDF-")
    assert str(raised.value) == DAMAGED_MESSAGE


# ---------- 텍스트 정리 ----------

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("세종\x00대왕", "세종대왕"),                    # 널 문자 제거
        ("훈민정음은 세종이 만든 글자\ud835", "훈민정음은 세종이 만든 글자"),    # 저장할 수 없는 글자 제거
        ("훈민정음은 세종이 만든 글자\ufffd", "훈민정음은 세종이 만든 글자"),    # 알 수 없는 글자(U+FFFD) 제거
        ("가" * 9 + "\ufffd", "가" * 9),               # 깨진 글자 10%까지는 유지
        ("가" * 8 + "\ufffd", ""),                    # 10%를 넘으면 쪽 전체 제외
        ("\u110c\u1169\u1109\u1165\u11ab", "조선"),     # 자음·모음 합치기 (NFC)
        ("  훈민정음 창제\n", "훈민정음 창제"),          # 앞뒤 공백만 제거
    ],
    ids=["null_char", "surrogate", "replacement_char", "broken_10_percent", "broken_over_10_percent", "nfc", "strip"],
)
def test_clean_text(raw, expected):
    # 한글은 PDF로 만들 수 없어 문자열을 직접 넣어 확인한다.
    assert _clean_text(raw) == expected