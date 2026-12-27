"""AI-API-007 · 주관식 채점 요청·인증·입력 검증 테스트."""

import pytest
from fastapi.testclient import TestClient

from app.clients.grading_client import GradingLlmClient
from app.main import app

URL = "/internal/ai/v1/subjective-gradings"
TOKEN = "grading-test-service-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(monkeypatch):
    # 로컬 설정과 관계없이 외부 DB와 실제 AI 호출을 차단한다. (AI-API-007)
    for name in ("DATABASE_URL", "NEO4J_URI", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("AI_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("FAKE_LLM", "true")
    monkeypatch.setenv("FAKE_LLM_DELAY_SECONDS", "0")

    with TestClient(app) as client:
        yield client


@pytest.fixture
def payload():
    return {
        "questionId": "q-1",
        "question": "물이 어는 온도는 몇 도인가요?",
        "answer": "100도입니다.",
        "referenceAnswer": "0도입니다.",
        "keywords": ["0도"],
        "gradingCriteria": "표준 기압에서 물의 어는점을 섭씨로 답하면 정답이다.",
    }


def test_grading_returns_original_question_id_and_result(client, payload):
    # 모의 클라이언트의 고정 오답도 정상 채점 결과이므로 200을 반환한다. (AI-API-007)
    response = client.post(URL, json=payload, headers=HEADERS)

    assert response.status_code == 200
    assert response.json() == {
        "questionId": "q-1",
        "correct": False,
        "reason": "개발용 모의 채점 결과입니다.",
    }


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token"}])
def test_grading_rejects_missing_or_invalid_token(client, payload, headers):
    response = client.post(URL, json=payload, headers=headers)

    assert response.status_code == 401
    assert response.json()["businessCode"] == "SERVICE_AUTH_FAILED"


def test_grading_returns_field_errors_for_missing_answer(client, payload):
    # 답안 누락은 입력 오류(400)로 처리한다. (AI-API-007)
    del payload["answer"]
    response = client.post(URL, json=payload, headers=HEADERS)

    assert response.status_code == 400
    body = response.json()
    assert body["businessCode"] == "INVALID_INPUT"
    assert body["fieldErrors"] == [
        {"field": "answer", "reason": "입력값을 확인해 주세요."}
    ]


@pytest.mark.parametrize(
    ("model_output", "status", "code", "message"),
    [
        # 실제 판정 불가는 모델이 correct를 null로 반환한 경우다. (AI-API-007)
        (
            '{"correct": null, "reason": "판정 근거가 부족합니다."}',
            422,
            "AI_INPUT_UNPROCESSABLE",
            "AI가 처리할 수 없는 입력입니다.",
        ),
        # 모델 응답 형식이 깨지면 원문을 노출하지 않고 서버 오류로 처리한다.
        (
            "잘못된 모델 응답",
            500,
            "INTERNAL_SERVER_ERROR",
            "서버 내부 오류가 발생했습니다.",
        ),
        # 모델 무응답은 Spring이 재시도할 수 있도록 503으로 반환한다. (AI-API-007)
        (
            "",
            503,
            "AI_SERVICE_UNAVAILABLE",
            "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.",
        ),
    ],
    ids=["ungradable", "invalid-model-output", "empty-model-response"],
)
def test_grading_returns_error_response(
    client, payload, monkeypatch, model_output, status, code, message
):
    async def fake_generate(self, prompt: str) -> str:
        return model_output

    monkeypatch.setattr(GradingLlmClient, "generate", fake_generate)
    response = client.post(URL, json=payload, headers=HEADERS)

    assert response.status_code == status
    assert response.json() == {
        "statusCode": status,
        "businessCode": code,
        "message": message,
    }
