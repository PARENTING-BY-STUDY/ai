"""AI-API-001 · 형식별 loader가 함께 쓰는 원문 텍스트, 원문 위치, 예외"""

from dataclasses import dataclass

# 형식과 관계없이 모든 loader가 동일 문구를 사용한다. 
# 해당 문구는 로그와 실패 사유에만 남는다.
ENCRYPTED_MESSAGE = "파일이 암호화되어 있어 읽을 수 없습니다."
DAMAGED_MESSAGE = "파일이 비어 있거나 손상되어 읽을 수 없습니다."
NO_TEXT_MESSAGE = "텍스트를 읽을 수 없는 파일입니다."


@dataclass(frozen=True, slots=True)
class SourceLocator:
    """원문 위치. 형식별로 쓰는 칸만 채우고, 나머지는 None으로 둔다."""

    page_no: int | None = None        # PDF
    line_start: int | None = None     # TXT, Markdown
    line_end: int | None = None       # TXT, Markdown
    heading: str | None = None        # Markdown, Word, 한글
    paragraph_no: int | None = None   # Word, 한글
    

@dataclass(frozen=True, slots=True)
class SourceText:
    """원문에서 추출한 텍스트와 그 위치를 한 묶음으로 담는다."""

    text: str
    locator: SourceLocator


class UnreadableSourceError(Exception):
    """원문에서 텍스트를 읽을 수 없을 때 발생한다.

    서비스가 실패 코드 AI_INPUT_UNPROCESSABLE로 바꾼다.
    문구에 원문 내용을 넣지 않는다. 
    """