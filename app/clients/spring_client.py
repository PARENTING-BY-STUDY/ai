"""처리 완료 콜백 전송 (AI-API-006)"""

import asyncio

from httpx import AsyncClient, InvalidURL, LocalProtocolError, TransportError, UnsupportedProtocol

from app.core.config import Settings
from app.core.logging import logger
from app.schemas.document import DocumentCallbackRequest

DOCUMENT_CALLBACK_PATH = "/internal/v1/ai-callbacks/document-processing"

# 재전송 대기 시간 (단위: 초)
RETRY_DELAYS = (1, 5, 15)


class SpringCallbackError(Exception):
    """콜백 전송 중단 (재전송 횟수 초과, 설정 오류, 비정상 응답)"""


class SpringClient:
    """Spring 콜백 전송 클라이언트 (일시적인 장애 시 재전송)"""

    def __init__(self, settings: Settings, http: AsyncClient):
        self._http = http
        self._url = settings.spring_base_url.rstrip("/") + DOCUMENT_CALLBACK_PATH
        self._headers = {"Authorization": f"Bearer {settings.ai_service_token.get_secret_value()}"}

    async def send_indexing_result(
        self, document_id: str, source_attempt_id: str, status: str, failure_code: str | None
    ) -> None:
        """색인 단계(INDEXING) 결과 전송"""
        await self.send_result("INDEXING", document_id, source_attempt_id, status, failure_code)

    async def send_result(
        self, stage: str, document_id: str, source_attempt_id: str, status: str, failure_code: str | None = None
    ) -> None:
        """단계별 처리 결과 전송 (최종 실패 시 SpringCallbackError 발생)"""
        # 완료 시 failureCode 제외 (null 전송 시 Spring에서 400)
        body = DocumentCallbackRequest(
            callback_id=source_attempt_id,
            document_id=document_id,
            stage=stage,
            status=status,
            failure_code=failure_code,
        ).model_dump(exclude_none=True)

        # 첫 전송은 대기 없이 실행
        for delay in (0, *RETRY_DELAYS):
            await asyncio.sleep(delay)
            failure = await self._post(body)
            if failure is None:
                return
            logger.warning("콜백 전송 실패 documentId=%s stage=%s cause=%s", document_id, stage, failure)
        raise SpringCallbackError("콜백 전송 중단: 재전송 횟수 초과")

    async def _post(self, body: dict[str, str]) -> str | None:
        """콜백 1회 전송 (성공 시 None, 재전송 필요 시 실패 원인 반환)"""
        try:
            response = await self._http.post(self._url, json=body, headers=self._headers)
        except (InvalidURL, UnsupportedProtocol, LocalProtocolError) as error:
            # 주소·토큰 설정 오류는 재전송 없이 즉시 종료
            raise SpringCallbackError(f"콜백 전송 중단: 주소·토큰 설정 오류 ({type(error).__name__})") from None
        except TransportError as error:
            # 서비스 토큰 노출 방지를 위해 예외 이름만 반환
            return type(error).__name__
        if response.status_code == 200:
            return None
        if response.is_server_error:
            return f"HTTP {response.status_code}"
        # 그 외 응답은 재전송해도 결과가 같아 즉시 종료
        raise SpringCallbackError(f"콜백 전송 중단: 비정상 응답 (HTTP {response.status_code})")
