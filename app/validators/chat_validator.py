"""LLM 답변 구조와 실제 원문 인용을 검증한다. (AI-API-005)"""

import json
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.repositories.chat_context_repository import ChatChunk
from app.schemas.chat import ChatSource

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
# 직접적인 명시 금지 화제는 모델 출력에 의존하기 전에 차단한다.
# 그 밖의 인물·브랜드·시대상 판별은 프롬프트의 REDIRECT 분기에서 처리한다.
_FORBIDDEN = re.compile(
    r"연애|성관계|성인물|(?<![가-힣])야한(?:\s|$)|성적\s*(?:화제|내용|행위)|폭력|살인|"
    r"스마트폰|휴대폰|아이폰|아이패드|노트북|유튜브|넷플릭스|틱톡|"
    r"\b(?:sex|porn|violence|murder|iphone|smartphone|youtube|netflix|tiktok)\b",
    re.IGNORECASE,
)


class ModelCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chunk_id: str = Field(min_length=1)
    quote: str = Field(min_length=1)


class ModelChatOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["ANSWER", "UNKNOWN", "REDIRECT", "UNPROCESSABLE"]
    answer: str
    citations: list[ModelCitation]


def is_forbidden(text: str) -> bool:
    return bool(_FORBIDDEN.search(unicodedata.normalize("NFKC", text)))


def parse_chat_output(raw: str) -> ModelChatOutput:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("모델 응답이 비어 있습니다.")
    text = raw.strip()
    if match := _FENCE.fullmatch(text):
        text = match.group(1)
    try:
        output = ModelChatOutput.model_validate(json.loads(text))
    except (ValueError, ValidationError) as exc:
        raise ValueError("모델 응답 형식이 올바르지 않습니다.") from exc
    if output.outcome == "ANSWER" and not output.answer.strip():
        raise ValueError("모델 답변이 비어 있습니다.")
    return output


def validate_citations(
    citations: list[ModelCitation], chunks: list[ChatChunk], allowed: set[str],
) -> list[ChatSource]:
    """모델은 원문 위치를 결정하지 않는다. 인용을 검증한 실제 저장 정보만 반환한다."""
    by_id = {chunk.chunk_id: chunk for chunk in chunks if chunk.document_id in allowed}
    sources = {}
    for citation in citations:
        chunk = by_id.get(citation.chunk_id)
        quote = " ".join(citation.quote.split())
        if chunk is None or not quote or quote not in " ".join(chunk.content.split()):
            # 일부 인용에 문제가 있어도 전체 학습 답변을 안전하게 근거 없음으로 처리한다.
            return []
        sources[chunk.chunk_id] = ChatSource(
            document_id=chunk.document_id, chunk_id=chunk.chunk_id,
            locator_id=chunk.locator_id, locator=chunk.locator,
        )
    return list(sources.values())
