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
from app.ontology.source_units import SourceUnit
from app.ontology.unit_candidates import analyze_units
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

        # 원 단원과 분할·통합 후보도 같은 트랜잭션에서 교체되고, 실패하면 이전 결과가 남는다. (AI-API-002)
        light = ConceptNode("빛", "빛", "에너지", ("8",))
        units = (SourceUnit("unit-1", 1, "1장", ("8",)), SourceUnit("unit-2", 2, "2장", ("9",)))
        water = ConceptNode("물", "물", "재료", ("9",))
        analysis = analyze_units(units, (light, water), ())
        with_units = ConceptGraph("50", "103", (light, water),
                                  source_units=analysis.units, unit_candidates=analysis.candidates)
        await graphs.replace_document_graph(with_units)
        await graphs.replace_document_graph(with_units)

        async def units_snapshot():
            result = await driver.execute_query("""
                MATCH (d:Document {documentId: '50'})
                OPTIONAL MATCH (d)-[:HAS_SOURCE_UNIT]->(s:SourceUnit)
                WITH d, collect(s.unitKey + ':' + s.title + ':' + reduce(t = '', k IN s.conceptKeys | t + k))
                     AS units
                OPTIONAL MATCH (d)-[:HAS_UNIT_CANDIDATE]->(u:UnitCandidate)-[:TARGETS]->(t:SourceUnit)
                WITH units, u, t ORDER BY t.order
                WITH units, u, collect(t.unitKey) AS targets
                OPTIONAL MATCH (u)-[c:COVERS]->(k:Concept)
                WITH units, u, targets, k ORDER BY c.order
                WITH units, u, targets, collect(k.key) AS covers
                RETURN units, collect([u.kind, u.reasonCode] + targets + covers) AS candidates
            """)
            record = result.records[0]
            return sorted(record["units"]), [c for c in record["candidates"] if c[0] is not None]

        assert await units_snapshot() == (
            ["unit-1:1장:빛", "unit-2:2장:물"], [["MERGE", "CONCEPT_SHORTAGE", "unit-1", "unit-2", "빛", "물"]]
        )
        without_units = ConceptGraph("50", "104", (light,))

        async def fail_units_before_commit(tx):
            await graphs._replace(tx, without_units)
            raise RuntimeError("단원 저장 중단")

        async with driver.session() as session:
            with pytest.raises(RuntimeError, match="단원 저장 중단"):
                await session.execute_write(fail_units_before_commit)
        assert (await units_snapshot())[1] != []
        await graphs.replace_document_graph(without_units)
        assert await units_snapshot() == ([], [])
        leftover = await driver.execute_query(
            "MATCH (n) WHERE n:SourceUnit OR n:UnitCandidate RETURN count(n) AS n"
        )
        assert leftover.records[0]["n"] == 0

        # 같은 자료를 동시에 저장해도 자료 노드 잠금 뒤에 이전 단원을 지우므로 중복이 생기지 않는다.
        # 결과는 두 시도 중 하나의 그래프 전체이며, 자료 노드의 sourceAttemptId와 단원 구성이 일치한다.
        # 어느 시도가 남을지(이전 시도의 덮어쓰기 방지)는 별도 과제다. (AI-API-002)
        def attempt_graph(attempt, titles):
            parts = tuple(SourceUnit(f"unit-{i}", i, title, (str(7 + i),)) for i, title in enumerate(titles, 1))
            nodes = tuple(ConceptNode(f"{attempt}-{i}", f"{attempt}-{i}", "", (str(7 + i),)) for i in range(1, 3))
            result = analyze_units(parts, nodes, ())
            return ConceptGraph("50", attempt, nodes,
                                source_units=result.units, unit_candidates=result.candidates)

        async with connection() as conn:
            await conn.execute("INSERT INTO tbl_source_locator VALUES (43, 50, 4, NULL, NULL, NULL, NULL);"
                               "INSERT INTO tbl_source_chunk VALUES (9, 43, '물');")
        expected = {
            "201": (["1장", "2장"], 1, 2),  # 단원 2개, 개념 부족으로 통합 후보 1개, TARGETS 2개
            "202": (["전체"], 0, 0),  # 단원 1개에 개념 2개, 후보 없음
        }
        for _ in range(5):
            await asyncio.gather(
                graphs.replace_document_graph(attempt_graph("201", ["1장", "2장"])),
                graphs.replace_document_graph(attempt_graph("202", ["전체"])),
            )
            state = await driver.execute_query("""
                MATCH (d:Document {documentId: '50'})
                OPTIONAL MATCH (d)-[:HAS_SOURCE_UNIT]->(s:SourceUnit)
                WITH d, s ORDER BY s.order
                WITH d, collect(s.title) AS titles
                OPTIONAL MATCH (d)-[:HAS_UNIT_CANDIDATE]->(u:UnitCandidate)
                OPTIONAL MATCH (u)-[t:TARGETS]->()
                WITH d, titles, count(DISTINCT u) AS candidates, count(t) AS targets
                OPTIONAL MATCH (d)-[:HAS_CONCEPT]->(c:Concept)
                WITH d, titles, candidates, targets, collect(c.key) AS concepts
                RETURN d.sourceAttemptId AS attempt, titles, candidates, targets, concepts
            """)
            # d 노드별 한 행이므로 시도 번호와 내용이 같은 중복 자료도 검출한다.
            assert len(state.records) == 1
            row = state.records[0]
            assert (row["titles"], row["candidates"], row["targets"]) == expected[row["attempt"]]
            assert sorted(row["concepts"]) == [f"{row['attempt']}-1", f"{row['attempt']}-2"]
            totals = await driver.execute_query("""
                MATCH (n) WHERE n.documentId = '50' AND (n:SourceUnit OR n:UnitCandidate OR n:Concept)
                RETURN count(n) AS n
            """)
            titles, candidates, _ = expected[row["attempt"]]
            assert totals.records[0]["n"] == len(titles) + candidates + 2

        # 순서대로 저장하면 나중 시도가 이전 시도의 단원·후보를 남김없이 대신한다.
        await graphs.replace_document_graph(attempt_graph("203", ["1장", "2장"]))
        await graphs.replace_document_graph(attempt_graph("204", ["전체"]))
        after_overwrite = await driver.execute_query("""
            MATCH (n) WHERE n.documentId = '50' AND (n:SourceUnit OR n:UnitCandidate)
            RETURN collect(labels(n)[0] + ':' + coalesce(n.title, n.candidateKey)) AS nodes
        """)
        assert after_overwrite.records[0]["nodes"] == ["SourceUnit:전체"]
