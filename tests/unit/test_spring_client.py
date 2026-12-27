"""처리 완료 콜백 전송 단위 테스트 (AI-API-006)"""

import asyncio
import json
import traceback

import httpx
import pytest
from pydantic import ValidationError

from app.clients import spring_client
from app.clients.spring_client import DOCUMENT_CALLBACK_PATH, SpringCallbackError, SpringClient
from app.core.config import Settings
from app.repositories.source_repository import COMPLETED, FAILED

TOKEN = "test-service-token"
DOCUMENT_ID = "50"
ATTEMPT_ID = "101"


@pytest.fixture
def waits(monkeypatch):
    """실제로 기다리지 않고, 기다리려던 시간만 기록한다."""
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(spring_client.asyncio, "sleep", fake_sleep)
    return recorded


def send(*results, stage="INDEXING", status=COMPLETED, failure_code=None, base_url="http://spring:8080"):
    """정해 둔 응답(상태 코드 또는 예외)을 차례로 받으며 전송하고, 보낸 요청과 오류를 돌려준다."""
    requests = []
    remaining = list(results)

    def respond(request):
        requests.append(request)
        result = remaining.pop(0)
        if isinstance(result, Exception):
            raise result
        return httpx.Response(result, json={"received": True})

    async def run():
        settings = Settings(_env_file=None, spring_base_url=base_url, ai_service_token=TOKEN)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            await SpringClient(settings, http).send_result(stage, DOCUMENT_ID, ATTEMPT_ID, status, failure_code)

    error = None
    try:
        asyncio.run(run())
    except SpringCallbackError as raised:
        error = raised
    return requests, error


# ---------- 보내는 내용 (4개) ----------

def test_completed_omits_failure_code(waits):
    # 내용 1: 성공은 명세의 네 칸만 보낸다. failureCode는 null로도 넣지 않는다. (Spring이 400으로 거절)
    requests, error = send(200)

    assert error is None
    assert len(requests) == 1
    assert requests[0].method == "POST"
    assert str(requests[0].url) == "http://spring:8080" + DOCUMENT_CALLBACK_PATH
    assert requests[0].headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(requests[0].content) == {
        "callbackId": ATTEMPT_ID, "documentId": DOCUMENT_ID, "stage": "INDEXING", "status": "COMPLETED",
    }


def test_failed_includes_failure_code(waits):
    # 내용 2: 실패는 실패 코드를 함께 보낸다.
    requests, _ = send(200, status=FAILED, failure_code="AI_SERVICE_UNAVAILABLE")

    body = json.loads(requests[0].content)
    assert (body["status"], body["failureCode"]) == ("FAILED", "AI_SERVICE_UNAVAILABLE")


def test_other_stage(waits):
    # 내용 3: 다른 단계(콘텐츠 생성)도 같은 메서드로 보낼 수 있다.
    requests, _ = send(200, stage="CONTENT_GENERATION")

    assert json.loads(requests[0].content)["stage"] == "CONTENT_GENERATION"


def test_base_url_with_trailing_slash(waits):
    # 내용 4: 기본 주소가 /로 끝나도 경로에 /가 겹치지 않는다.
    requests, _ = send(200, base_url="http://spring:8080/")

    assert str(requests[0].url) == "http://spring:8080" + DOCUMENT_CALLBACK_PATH


# ---------- 보내지 않는 내용 (1개) ----------

@pytest.mark.parametrize(
    "invalid",
    [
        {"status": FAILED},
        {"status": FAILED, "failure_code": " "},
        {"status": FAILED, "failure_code": "A" * 65},
        {"status": COMPLETED, "failure_code": "AI_SERVICE_UNAVAILABLE"},
        {"status": "PROCESSING"},
        {"stage": "CURRICULUM"},
    ],
    ids=["no-code", "blank-code", "long-code", "completed-with-code", "not-finished", "backend-stage"],
)
def test_reject_before_sending(waits, invalid):
    # 거절 1: Spring이 400으로 거절할 내용은 전송하기 전에 막는다.
    with pytest.raises(ValidationError):
        send(200, **invalid)


# ---------- 재전송 (4개) ----------

@pytest.mark.parametrize(
    "failure",
    [500, 503, httpx.ConnectError("연결 거부"), httpx.ReadTimeout("시간 초과")],
    ids=["500", "503", "connect", "timeout"],
)
def test_resend_same_body(waits, failure):
    # 재전송 1: 5xx·연결 실패·시간 초과는 1초 뒤 같은 callbackId와 내용으로 다시 보낸다.
    requests, error = send(failure, 200)

    assert error is None
    assert len(requests) == 2
    assert requests[0].content == requests[1].content
    assert waits == [0, 1]


def test_stop_after_three_resends(waits):
    # 재전송 2: 처음 1회 + 재전송 3회(1·5·15초)까지 실패하면 오류로 끝낸다.
    requests, error = send(503, 503, 503, 503)

    assert error is not None
    assert len(requests) == 4
    assert waits == [0, 1, 5, 15]


@pytest.mark.parametrize("status_code", [400, 401, 403, 404, 202, 204, 302])
def test_no_resend_when_rejected(waits, status_code):
    # 재전송 3: 4xx와 명세에 없는 응답은 다시 보내도 결과가 같아 한 번만 보낸다.
    requests, error = send(status_code)

    assert str(status_code) in str(error)
    assert len(requests) == 1


@pytest.mark.parametrize(
    "failure",
    [httpx.UnsupportedProtocol("http:// 누락"), httpx.InvalidURL("잘못된 포트")],
    ids=["no-scheme", "bad-port"],
)
def test_no_resend_when_url_is_invalid(waits, failure):
    # 재전송 4: 주소 설정 오류는 다시 보내도 결과가 같아 한 번만 보낸다.
    requests, error = send(failure)

    assert "설정 오류" in str(error)
    assert len(requests) == 1


# ---------- 로그 (2개) ----------

def test_token_not_exposed(waits):
    # 로그 1: 원래 오류 문구에 토큰이 있어도 예외 기록에 남기지 않는다.
    leaked = httpx.LocalProtocolError(f"Illegal header value b'Bearer {TOKEN}'")

    _, error = send(leaked)

    printed = "".join(traceback.format_exception(error))
    assert "LocalProtocolError" in printed
    assert TOKEN not in printed


def test_input_not_exposed_when_rejected(waits):
    # 로그 2: 검증에서 막힌 값(원문이 섞일 수 있음)은 예외 기록에 남기지 않는다.
    with pytest.raises(ValidationError) as raised:
        send(200, status=COMPLETED, failure_code="원문 일부")

    assert "콜백 검증 실패: 완료 상태에 실패 코드 있음" in str(raised.value)
    assert "원문 일부" not in str(raised.value)
