"""AI-API-008 · 주관식 추가 문항 생성

POST /internal/ai/v1/subjective-question-generations
- 접두어(/internal/ai/v1)는 app/main.py, 서비스 토큰 인증은 app/api/v1/router.py에서 붙는다.
- 문항 1개를 만들어 바로 응답한다. 저장과 재시도는 Spring이 맡는다. (DEC-AI-016, DEC-AI-017)
- 오류는 AI-API-003의 LearningRoute가 명세 형식 { statusCode, businessCode, message }로 바꾼다.
"""

from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_neo4j, get_postgres
from app.api.v1.learning import LearningRoute
from app.repositories.learning_context_repository import DbLearningContextRepository
from app.repositories.subjective_question_repository import DbSubjectiveQuestionRepository
from app.schemas.learning import ErrorResponse
from app.schemas.subjective_question import (
    SubjectiveQuestionGenerationRequest,
    SubjectiveQuestionGenerationResponse,
)
from app.services.learning_content_service import LearningContentError
from app.services.subjective_question_service import SubjectiveQuestionService

router = APIRouter(tags=["learning"], route_class=LearningRoute)


def get_subjective_question_service(request: Request) -> SubjectiveQuestionService:
    """요청마다 저장소를 새로 만들고, DB 연결은 조회하는 동안에만 빌린다."""
    state = request.app.state
    # 설정되지 않은 자원이 있으면 문항을 만들 수 없으므로 503으로 알린다.
    if state.llm_client is None or state.postgres is None or state.neo4j is None:
        raise LearningContentError.unavailable()
    postgres = partial(asynccontextmanager(get_postgres), request)
    contexts = DbLearningContextRepository(postgres, partial(asynccontextmanager(get_neo4j), request))
    return SubjectiveQuestionService(state.llm_client, contexts, DbSubjectiveQuestionRepository(postgres))


# Swagger 문서에 보여 줄 오류 목록
_ERROR_DOCS = {
    status: {"model": ErrorResponse, "description": code}
    for status, code in [
        (400, "INVALID_INPUT"), (401, "SERVICE_AUTH_FAILED"), (403, "ACCESS_DENIED"),
        (422, "AI_INPUT_UNPROCESSABLE"), (500, "INTERNAL_SERVER_ERROR"), (503, "AI_SERVICE_UNAVAILABLE"),
    ]
}


@router.post(
    "/subjective-question-generations",
    status_code=201,
    response_model=SubjectiveQuestionGenerationResponse,
    responses=_ERROR_DOCS,
    summary="주관식 추가 문항 생성 (AI-API-008)",
)
async def generate_subjective_question(
    body: SubjectiveQuestionGenerationRequest,
    service: Annotated[SubjectiveQuestionService, Depends(get_subjective_question_service)],
) -> SubjectiveQuestionGenerationResponse:
    return await service.generate(body)
