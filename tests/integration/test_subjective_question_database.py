"""AI-API-008 노트 칸 조회 실DB 검증. RUN_CONCEPT_DB_TESTS=1일 때 일회용 Docker DB만 사용한다."""

import asyncio
import os
import secrets
import sys
from contextlib import asynccontextmanager

import pytest
from psycopg import AsyncConnection, OperationalError

from app.repositories.learning_context_repository import EvidenceChunk, InMemoryLearningContextRepository
from app.repositories.subjective_question_repository import (
    DbSubjectiveQuestionRepository,
    StoredNoteBlock,
    StoredQuestion,
)
from app.schemas.learning import SubjectiveType
from app.schemas.subjective_question import SubjectiveQuestionGenerationRequest
from app.services.learning_content_service import LearningContentError
from app.services.subjective_question_service import SubjectiveQuestionService
from tests.integration.test_concept_databases import _database
from tests.integration.test_learning_database import SCHEMA

# 소주제 1은 자료 50, 소주제 2는 자료 51에 속한다. 위치 42·43은 자료 50, 44는 자료 51의 것이다.
SEED = """
INSERT INTO tbl_source VALUES (50), (51);
INSERT INTO tbl_source_locator (locator_id, source_id, page_no) VALUES (42, 50, 3), (43, 50, 4), (44, 51, 1);
INSERT INTO tbl_subtopic (subtopic_id, source_id, subtopic_title, sort_no) VALUES (1, 50, '가', 1), (2, 51, '나', 1),
    (3, 50, '다', 2), (4, 50, '라', 3);
INSERT INTO tbl_subtopic_concept (subtopic_id, concept_key) VALUES (1, 'c1'), (2, 'c1'), (3, 'c3'), (4, 'c4');
INSERT INTO tbl_note_block (block_id, subtopic_id, block_no, block_type, render_payload) VALUES
    (12, 1, 2, 'SUMMARY', '{"content": "둘째 칸"}'), (11, 1, 1, 'QA', '{"content": "첫 칸"}'),
    (13, 1, 3, 'QA', '{"content": "근거 없는 칸"}'), (14, 1, 4, 'QA', '{"content": "다른 자료를 근거로 쓴 칸"}'),
    (15, 1, 5, 'QA', '{"content": "  "}'), (16, 1, 6, 'QA', '{"content": "근거 문장이 빈 칸"}'),
    (17, 1, 7, 'QA', '{"content": "근거 하나만 빈 칸"}'), (41, 4, 1, 'QA', '{"content": "근거 문장이 모두 빈 칸"}'), (21, 2, 1, 'QA', '{"content": "다른 소주제의 칸"}');
INSERT INTO tbl_note_block_evidence (block_id, locator_id, evidence_excerpt) VALUES
    (11, 42, '가'), (11, 43, '나'), (12, 43, '다'), (14, 44, '라'), (15, 42, '마'), (21, 44, '바'),
    (16, 42, ''), (16, 43, E' \\t\\n'), (17, 42, '  '), (17, 43, '사'), (41, 42, ''), (41, 43, '   ');
INSERT INTO tbl_question (question_id, subtopic_id, concept_keys, question_kind, subjective_kind, prompt) VALUES
    (1, 1, '{c1}', 'WRITTEN_ANSWER', 'DEFINITION', '먼저 만든 정의형'),
    (2, 1, '{c0,c1}', 'WRITTEN_ANSWER', 'DEFINITION', '나중에 만든 정의형'),
    (3, 1, '{c1}', 'WRITTEN_ANSWER', 'APPLICATION', '다른 유형'), (4, 1, '{c9}', 'WRITTEN_ANSWER', 'DEFINITION', '다른 개념'),
    (5, 2, '{c1}', 'WRITTEN_ANSWER', 'DEFINITION', '다른 소주제'), (6, 1, '{c1}', 'TIMED_OX', NULL, '주관식이 아닌 문항');
"""

# 100개 한도 확인용. 소주제 3에 문항 101개를 번호 순서대로 넣는다. 번호가 클수록 최근 문항이다.
# 위의 다른 확인에 영향을 주지 않도록 문항이 없던 소주제 3과 개념 c3을 쓴다.
SEED_101_QUESTIONS = """
INSERT INTO tbl_question (question_id, subtopic_id, concept_keys, question_kind, subjective_kind, prompt)
SELECT 1000 + n, 3, '{c3}', 'WRITTEN_ANSWER', 'DEFINITION', '문항 ' || n FROM generate_series(1, 101) AS n;
"""


class ForbiddenLlm:
    """부르면 바로 실패하는 LLM. 자료가 부족할 때 호출하지 않는지 확인한다."""

    async def generate(self, prompt: str) -> str:
        pytest.fail("자료가 부족하면 LLM을 부르지 않아야 한다.")


async def verify(connection):
    repo = DbSubjectiveQuestionRepository(connection)
    # 칸 순서대로 나오고, 근거가 여러 개여도 칸은 한 번만 나온다.
    # 근거 없는 칸(13), 다른 자료를 근거로 쓴 칸(14), 내용이 빈 칸(15), 다른 소주제의 칸(21)은 빠진다.
    # 근거 문장이 비었거나 공백뿐인 칸(16)도 빠지고, 일부만 빈 칸(17)은 내용이 있는 근거(43)만 남는다.
    assert await repo.find_note_blocks("50", "1", "c1") == [
        StoredNoteBlock("11", "QA", "첫 칸", frozenset({"42", "43"})),
        StoredNoteBlock("12", "SUMMARY", "둘째 칸", frozenset({"43"})),
        StoredNoteBlock("17", "QA", "근거 하나만 빈 칸", frozenset({"43"})),
    ]
    # 다른 자료의 소주제, 소주제에 없는 개념, 없는 소주제는 연결되지 않은 요청이다.
    for ids in (("51", "1", "c1"), ("50", "1", "c3"), ("50", "9", "c1")):
        assert await repo.find_note_blocks(*ids) is None
    # 연결은 맞지만 아직 노트 칸이 없는 소주제는 빈 목록이다.
    assert await repo.find_note_blocks("50", "3", "c3") == []

    # 같은 소주제·개념·유형의 주관식 문항만 최근 것부터 나온다. 개념이 여러 개인 문항도 찾는다.
    assert await repo.find_existing_questions("1", "c1", SubjectiveType.DEFINITION) == [
        StoredQuestion("나중에 만든 정의형"), StoredQuestion("먼저 만든 정의형"),
    ]
    assert await repo.find_existing_questions("1", "c1", SubjectiveType.COMPARISON) == []

    # 문항이 101개면 최근 100개(101번부터 2번까지)만 나오고, 가장 오래된 1번 하나만 빠진다.
    limited = await repo.find_existing_questions("3", "c3", SubjectiveType.DEFINITION)
    assert [question.prompt for question in limited] == [f"문항 {n}" for n in range(101, 1, -1)]

    # 쓸 수 있는 근거 문장이 하나도 없는 소주제(4)는 근거 원문이 있어도 422로 끝나고, 유료 LLM을 부르지 않는다.
    contexts = InMemoryLearningContextRepository([EvidenceChunk("50", "42", "p.3", "원문")], [])
    service = SubjectiveQuestionService(ForbiddenLlm(), contexts, repo)
    request = SubjectiveQuestionGenerationRequest(document_id="50", subtopic_id="4", concept_id="c4", type="DEFINITION")
    with pytest.raises(LearningContentError) as error:
        await service.generate(request)
    assert error.value.status_code == 422


@pytest.mark.skipif(os.getenv("RUN_CONCEPT_DB_TESTS") != "1", reason="일회용 Docker DB 선택 실행")
def test_find_note_blocks():
    password = secrets.token_hex(16)

    async def main(port):
        @asynccontextmanager
        async def connection():
            async with await AsyncConnection.connect(
                host="127.0.0.1", port=port, user="postgres", password=password, connect_timeout=3
            ) as conn:
                yield conn

        # 컨테이너가 켜질 때까지 최대 60초 기다린다.
        for attempt in range(60):
            try:
                async with connection():
                    break
            except OperationalError:
                if attempt == 59:
                    raise
                await asyncio.sleep(1)
        async with connection() as conn:
            await conn.execute(SCHEMA + SEED + SEED_101_QUESTIONS)
        await verify(connection)

    with _database("pgvector/pgvector:pg17", 5432, "POSTGRES_PASSWORD", password) as port:
        # Windows 기본 Proactor 루프는 Psycopg 비동기 연결을 지원하지 않는다.
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(main(port))
