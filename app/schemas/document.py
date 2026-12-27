"""자료 색인 및 처리 완료 콜백 DTO"""

from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from app.schemas.base import CamelModel


class DocumentIndexingRequest(CamelModel):
    """자료 색인 요청 (AI-API-001)"""

    # 공통 자료 번호 (숫자 1~18자리)
    document_id: str = Field(pattern=r"^\d{1,18}$")
    # 원본 파일 경로 (공유 폴더 기준)
    file_ref: str = Field(pattern=r"\S")


class DocumentIndexingResponse(CamelModel):
    """자료 색인 접수 응답 (처리 결과는 콜백으로 전달)"""

    document_id: str


class DocumentCallbackRequest(CamelModel):
    """처리 완료 콜백 요청 (AI-API-006)"""

    # 검증 실패 시 로그에서 입력값 제외
    model_config = ConfigDict(hide_input_in_errors=True)

    # 작업 번호 (재전송 시에도 동일)
    callback_id: str = Field(pattern=r"^0*[1-9][0-9]*$", max_length=18)
    # 공통 자료 번호
    document_id: str = Field(pattern=r"^0*[1-9][0-9]*$", max_length=18)
    # 색인 / 개념 추출 / 콘텐츠 생성
    stage: Literal["INDEXING", "CONCEPT_EXTRACTION", "CONTENT_GENERATION"]
    status: Literal["COMPLETED", "FAILED"]
    # 실패 코드 (완료 시 생략)
    failure_code: str | None = Field(default=None, pattern=r"\S", max_length=64)

    @model_validator(mode="after")
    def validate_failure_code(self):
        """FAILED일 때만 실패 코드 포함"""
        if self.status == "FAILED" and self.failure_code is None:
            raise ValueError("콜백 검증 실패: 실패 코드 없음")
        if self.status == "COMPLETED" and self.failure_code is not None:
            raise ValueError("콜백 검증 실패: 완료 상태에 실패 코드 있음")
        return self