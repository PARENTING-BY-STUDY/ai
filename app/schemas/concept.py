"""AI-API-002 · 개념 및 관계 추출 스키마

- Spring ↔ FastAPI 요청·응답: CamelModel을 상속해 JSON은 camelCase(documentId)로 주고받는다.
- LLM 출력: LLM에게 받는 JSON 형식. Spring과 주고받지 않으므로 snake_case를 그대로 쓴다.
"""

from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PrivateAttr, field_validator

from app.ontology.concept_graph import RelationType, RuleKind
from app.schemas.base import CamelModel

# ==================================================
# Spring ↔ FastAPI 요청·응답
# ==================================================


class ConceptExtractionRequest(CamelModel):
    """POST /internal/ai/v1/concept-extractions 요청 본문."""

    # 명세(DEC-AI-002): Spring이 확인한 공통 자료 번호(tbl_source.source_id)를 문자열로 보낸다.
    # Pydantic 기본 설정은 숫자 50을 문자열 "50"으로 바꾸지 않으므로 숫자로 오면 400이 된다.
    document_id: str = Field(min_length=1, max_length=64, examples=["50"])

    @field_validator("document_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        # 공백만 있는 값("  ")도 누락과 같게 본다.
        value = value.strip()
        if not value:
            raise ValueError("documentId가 비어 있습니다.")
        return value


class ConceptExtractionResponse(CamelModel):
    """200 응답. 저장한 개념 수와 관계 수만 돌려준다(상세 결과는 Neo4j에서 조회)."""

    document_id: str
    concept_count: int = Field(ge=0)
    relation_count: int = Field(ge=0)


class ErrorResponse(CamelModel):
    """명세 공통 오류 형식: { statusCode, businessCode, message }"""

    status_code: int
    business_code: str
    message: str


# ==================================================
# LLM 출력 형식
# ==================================================
# LLM은 필드를 빼먹거나 모르는 필드를 덧붙일 수 있다.
# - 모르는 필드는 무시한다(extra="ignore").
# - 항목 하나의 형식이 틀리면 그 항목만 버린다(validators의 parse_llm_output).
#   전체 구조가 틀렸거나 쓸 수 있는 항목이 없을 때만 서비스에서 재요청한다.
# - 내용 검증(존재하지 않는 개념 참조, 근거 없는 항목 등)은 validators에서 한다.


def _ids_to_str(value):
    # LLM이 청크 ID를 숫자(101)로 줄 때가 있어 문자열("101")로 맞춘다. null은 근거 없음과 같게 본다.
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list) else value


# 근거 청크 ID 목록. 비어 있어도 형식 오류로 보지 않고, 근거 없는 항목은 validators에서 버린다.
ChunkIds = Annotated[list[str], BeforeValidator(_ids_to_str)]


def _to_str(value):
    # 숫자 ID(101)나 null이 와도 형식 오류로 만들지 않는다. 빈 값은 원 단원을 만들 때 버린다.
    return "" if value is None else str(value)


def _none_to_empty(value):
    # 정의는 없어도 되는 값이다. null 하나 때문에 근거가 있는 개념을 버리지 않는다.
    return "" if value is None else value


class _LlmModel(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class LlmConcept(_LlmModel):
    name: str = Field(min_length=1, max_length=100)
    definition: Annotated[str, BeforeValidator(_none_to_empty)] = ""
    chunk_ids: ChunkIds = Field(default_factory=list)


class LlmRelation(_LlmModel):
    type: RelationType
    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    chunk_ids: ChunkIds = Field(default_factory=list)


class LlmRule(_LlmModel):
    concept: str = Field(min_length=1)
    kind: RuleKind
    text: str = Field(min_length=1, max_length=500)
    chunk_ids: ChunkIds = Field(default_factory=list)


class LlmSection(_LlmModel):
    """모델이 표시한 원 단원 시작 위치. 제목이 보이는 청크 ID와 제목 문구다."""

    title: Annotated[str, BeforeValidator(_to_str)] = ""
    start_chunk_id: Annotated[str, BeforeValidator(_to_str)] = ""


def _sections_or_empty(value):
    # 단원 경계는 보조 정보다. 모양이 틀려도 개념 추출 전체를 다시 요청하지 않도록 목록 안의 객체만 남긴다.
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


class LlmExtractionOutput(_LlmModel):
    """LLM이 한 번의 호출(청크 묶음 1개)에 돌려주는 JSON 전체."""

    concepts: list[LlmConcept] = Field(default_factory=list)
    relations: list[LlmRelation] = Field(default_factory=list)
    rules: list[LlmRule] = Field(default_factory=list)
    sections: Annotated[list[LlmSection], BeforeValidator(_sections_or_empty)] = Field(default_factory=list)

    # 형식이 틀려 버린 항목 수. LLM이 보내는 값이 아니라 parse_llm_output이 세어 넣는다.
    _malformed_count: int = PrivateAttr(default=0)

    @property
    def malformed_count(self) -> int:
        return self._malformed_count
