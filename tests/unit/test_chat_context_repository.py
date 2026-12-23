"""AI-API-005 · 검색 쿼리 바인딩과 원문 위치 형식 검증."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from app.repositories.chat_context_repository import ChatChunk, DbChatContextRepository, format_locator


@pytest.mark.parametrize("parts,expected", [
    ((3, None, None, None, None), "p.3"),
    ((None, 2, 5, None, None), "2~5줄"),
    ((None, 2, 2, "제목", None), "제목 · 2줄"),
    ((None, None, None, "제목", 4), "제목 · 4문단"),
])
def test_format_locators(parts, expected):
    assert format_locator(*parts) == expected


def test_empty_scopes_never_open_connections():
    @asynccontextmanager
    async def no_connection():
        pytest.fail("빈 허용 범위에서 DB에 접근했다")
        yield

    async def run():
        repository = DbChatContextRepository(no_connection, no_connection)
        seed = ChatChunk("50", "1", "10", "p.1", "학습 원문")
        assert await repository.find_similar([], [1.0], 6) == []
        assert await repository.find_graph_facts([], [seed]) == []
        assert await repository.find_graph_facts(["99"], [seed]) == []
        assert await repository.find_chunks([], [("50", "1")]) == []
        assert await repository.find_chunks(["50"], [("99", "1")]) == []

    asyncio.run(run())


def test_vector_and_expansion_pass_scoped_parameters():
    async def run():
        cursor = AsyncMock()
        cursor.fetchall.return_value = [(50, 1, 10, 3, None, None, None, None, "원문")]
        connection = AsyncMock()
        connection.execute.return_value = cursor

        @asynccontextmanager
        async def open_connection():
            yield connection

        repository = DbChatContextRepository(open_connection, open_connection)
        chunks = await repository.find_similar(["50"], [1.0, 0.0], 6)
        query, parameters = connection.execute.await_args.args
        assert "l.source_id = ANY" in query and "c.embedding <=>" in query
        assert parameters[0] == [50] and parameters[2] == 6
        assert chunks == [ChatChunk("50", "1", "10", "p.3", "원문")]
        await repository.find_chunks(["50"], [("50", "1"), ("99", "2"), ("50", "invalid")])
        query, parameters = connection.execute.await_args.args
        assert "l.source_id = requested.source_id" in query
        assert parameters == ([50], [1], [50])

    asyncio.run(run())


def test_graph_filters_seeds_returned_documents_and_invalid_chunk_ids():
    class Rows:
        async def __aiter__(self):
            yield {"document": "50", "kind": "HAS_CONDITION", "source": "개념", "target": "조건",
                   "chunks": ["1", "invalid", "9223372036854775808"]}
            yield {"document": "99", "kind": "CONCEPT", "source": "외부", "target": "",
                   "chunks": ["2"]}

    async def run():
        session = AsyncMock()
        session.run.return_value = Rows()

        @asynccontextmanager
        async def open_session():
            yield session

        repository = DbChatContextRepository(open_session, open_session)
        facts = await repository.find_graph_facts(["50"], [
            ChatChunk("50", "1", "10", "p.3", "근거"),
            ChatChunk("99", "2", "20", "p.4", "외부"),
        ])
        assert len(facts) == 1 and facts[0].chunk_ids == ("1",)
        assert session.run.await_args.kwargs == {
            "documents": ["50"], "seeds": [{"documentId": "50", "chunkId": "1"}],
        }
        assert "other.documentId = d.documentId" in session.run.await_args.args[0]

    asyncio.run(run())


def test_graph_limits_follow_vector_rank_and_prefer_rules():
    from app.repositories.chat_context_repository import _GRAPH

    # Cypher가 이름순으로 자르기 전에 벡터 검색 순위와 조건·예외를 적용한다.
    assert "min(seedRank) AS seedRank" in _GRAPH
    assert _GRAPH.index("ORDER BY seedRank, hasRule DESC") < _GRAPH.index("LIMIT 12")
    assert _GRAPH.index("WHEN 'HAS_EXCEPTION' THEN 0") < _GRAPH.index("LIMIT 24")
