"""AI-API-001 · 원문 분할 및 임베딩 요청·응답"""

from pydantic import Field

from app.schemas.base import CamelModel


class DocumentIndexingRequest(CamelModel):
    # 공통 자료 번호 문자열. 
    # 숫자가 아니면 400으로 막는다. (AI-API-001)
    document_id: str = Field(pattern=r"^\d{1,18}$")
    # 저장된 원본 파일 참조(공유 볼륨 안 경로)
    file_ref: str = Field(pattern=r"\S")


class DocumentIndexingResponse(CamelModel):
    # 비동기 접수(202) 응답 
    # 처리 결과는 완료 콜백으로 전달한다. (AI-API-001, AI-API-006)
    document_id: str