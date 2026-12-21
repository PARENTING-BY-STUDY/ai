"""AI-API-002 → 003 실DB 검증. RUN_CONCEPT_DB_TESTS=1일 때 일회용 Docker DB만 사용한다."""

import asyncio
import os
import secrets
import subprocess
import sys
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace

import pytest
from neo4j import AsyncGraphDatabase
from psycopg import AsyncConnection, OperationalError

from app.ontology.concept_graph import ConceptGraph, ConceptNode, ConceptRule, RuleKind
from app.repositories.chunk_repository import PostgresChunkRepository
from app.repositories.concept_graph_repository import Neo4jConceptGraphRepository
from app.repositories.learning_context_repository import DbLearningContextRepository


@contextmanager
def _database(image, port, variable, value):
    # 임의 포트를 로컬에만 공개하고 생성한 컨테이너 ID로만 종료한다.
    container = subprocess.check_output(
        ["docker", "run", "--rm", "-d", "-p", f"127.0.0.1::{port}", "-e", variable, image],
        env={**os.environ, variable: value}, text=True,
    ).strip()
    try:
        address = subprocess.check_output(["docker", "port", container, str(port)], text=True)
        yield int(address.strip().rsplit(":", 1)[1])
    finally:
        subprocess.run(["docker", "stop", "-t", "5", container], check=True)


@pytest.mark.skipif(os.getenv("RUN_CONCEPT_DB_TESTS") != "1", reason="일회용 Docker DB 선택 실행")
def test_extract_replace_rollback_and_read_evidence():
    password = secrets.token_hex(16)
    with (
        _database("pgvector/pgvector:pg17", 5432, "POSTGRES_PASSWORD", password) as pg,
        _database("neo4j:5.26-community", 7687, "NEO4J_AUTH", f"neo4j/{password}") as bolt,
    ):
        # Windows 기본 Proactor 루프는 Psycopg 비동기 연결을 지원하지 않는다.
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=factory) as runner:
            runner.run(_verify(pg, bolt, password))


async def _verify(pg, bolt, password):
    @asynccontextmanager
    async def connection():
        async with await AsyncConnection.connect(
            host="127.0.0.1", port=pg, user="postgres", password=password, connect_timeout=3
        ) as conn:
            yield conn

    async with AsyncGraphDatabase.driver(
        f"bolt://127.0.0.1:{bolt}", auth=("neo4j", password), connection_timeout=3
    ) as driver:
        from neo4j.exceptions import ServiceUnavailable

        for attempt in range(60):
            try:
                async with connection():
                    await driver.verify_connectivity()
                break
            except (OperationalError, ServiceUnavailable, OSError):
                if attempt == 59:
                    raise
                await asyncio.sleep(1)

        # 테스트에 필요한 열만 구성한다. 운영 DB나 Flyway 파일에는 접근하지 않는다.
        async with connection() as conn:
            await conn.execute("""
                CREATE TABLE tbl_source (source_id bigint PRIMARY KEY);
                CREATE TABLE tbl_source_locator (locator_id bigint PRIMARY KEY, source_id bigint,
                    page_no int, line_start int, line_end int, heading text, paragraph_no int);
                CREATE TABLE tbl_source_chunk (chunk_id bigint PRIMARY KEY, locator_id bigint, chunk_text text);
                INSERT INTO tbl_source VALUES (50), (51);
                INSERT INTO tbl_source_locator VALUES (42, 50, 3, NULL, NULL, NULL, NULL);
                INSERT INTO tbl_source_chunk VALUES (8, 42, '빛과 광합성');
            """)
        chunks = PostgresChunkRepository(connection)
        assert await chunks.find_chunks("99") is None
        assert await chunks.find_chunks("51") == []
        assert (await chunks.find_chunks("50"))[0].content == "빛과 광합성"

        graphs = Neo4jConceptGraphRepository(driver.session)
        node = ConceptNode("광합성", "광합성", "이전 정의", ("8",))
        rule = ConceptRule(node.key, RuleKind.CONDITION, "빛", ("8",))
        graph = ConceptGraph("50", "101", (node,), rules=(rule,))
        await graphs.replace_document_graph(graph)
        await graphs.replace_document_graph(graph)
        context = DbLearningContextRepository(connection, driver.session)
        concept, = await context.find_concepts(["50"], [node.key])
        assert concept.conditions == ("빛",)
        evidence, = await context.find_evidence(["50"], [node.key])
        assert (evidence.locator_id, evidence.locator, evidence.content) == ("42", "p.3", "빛과 광합성")
        assert await context.find_evidence(["51"], [node.key]) == []

        updated = ConceptGraph("50", "102", (replace(node, definition="새 정의"),))

        async def fail_before_commit(tx):
            await graphs._replace(tx, updated)
            raise RuntimeError("저장 중단")

        async with driver.session() as session:
            with pytest.raises(RuntimeError, match="저장 중단"):
                await session.execute_write(fail_before_commit)
        before = DbLearningContextRepository(connection, driver.session)
        assert await before.find_concepts(["50"], [node.key]) == [concept]
        await graphs.replace_document_graph(updated)
        after = DbLearningContextRepository(connection, driver.session)
        current, = await after.find_concepts(["50"], [node.key])
        assert current.definition == "새 정의" and not current.conditions
        result = await driver.execute_query("MATCH (r:Rule) RETURN count(r) AS n")
        assert result.records[0]["n"] == 0
