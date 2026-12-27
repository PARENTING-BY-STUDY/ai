"""AI-API-008 · 주관식 추가 문항 생성의 요청·응답

공통 오류 형식(ErrorResponse), 근거(SourceRef), 주관식 유형(SubjectiveType)은 AI-API-003에서 만든 것을 그대로 쓴다.
"""

from typing import Annotated

from pydantic import Field, StringConstraints

from app.schemas.base import CamelModel
from app.schemas.learning import SourceRef, SubjectiveType

# DB 번호를 담은 문자열. 이 번호로 DB를 조회하므로 숫자가 아니면 400이다.
# 0으로 시작하는 값("050")은 조회 결과의 번호("50")와 글자가 달라 근거를 못 찾으므로 처음부터 받지 않는다.
DbIdText = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,17}$")]

# 개념 ID는 AI-API-002가 개념 이름으로 만든 키다. 숫자가 아니며 최대 100자까지 저장된다.
ConceptIdText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


# 비어 있으면 안 되는 글. 앞뒤 공백을 지운 뒤 한 글자 이상이어야 하므로 공백만 있는 글도 거절한다.
RequiredText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class SubjectiveQuestionGenerationRequest(CamelModel):
    """POST /internal/ai/v1/subjective-question-generations 요청 본문. 네 값 모두 필수다."""

    document_id: DbIdText = Field(examples=["50"])  # 공통 자료 번호(tbl_source.source_id)
    subtopic_id: DbIdText = Field(examples=["1"])  # 소주제 번호(tbl_subtopic.subtopic_id)
    concept_id: ConceptIdText = Field(examples=["concept-1"])  # 문항을 만들 개념
    type: SubjectiveType  # 정의형·적용형·비교형 중 하나


class SubjectiveQuestionGenerationResponse(CamelModel):
    """새로 만든 주관식 문항 1개.

    필수 값은 validators에서 이미 확인하지만, 명세를 어긴 응답이 나가지 않도록 응답 모델에서도 한 번 더 막는다.
    아직 DB에 저장하기 전이라 questionId는 없다. 번호는 Spring이 저장할 때 생긴다. (DEC-AI-017)
    """

    type: SubjectiveType
    question: RequiredText
    reference_answer: RequiredText
    grading_criteria: RequiredText  # 주관식 AI 채점(AI-API-007)에 전달되므로 비어 있으면 안 된다.
    keywords: list[str]
    note_block_ref: RequiredText  # 이미 저장된 노트 칸 번호(tbl_note_block.block_id)
    sources: list[SourceRef] = Field(min_length=1)  # 근거 1건 이상
