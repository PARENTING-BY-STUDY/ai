"""AI-API-002 → 003 실DB 검증. RUN_CONCEPT_DB_TESTS=1일 때 일회용 Docker DB만 사용한다."""

import asyncio
import json
import os
import secrets
import subprocess
import sys
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace

import pytest
from neo4j import AsyncGraphDatabase
from psycopg import AsyncConnection, OperationalError
from psycopg.errors import LockNotAvailable

from app.ontology.concept_graph import (
    ConceptGraph,
    ConceptNode,
    ConceptRelation,
    ConceptRule,
    RelationType,
    RuleKind,
)
from app.ontology.source_units import SourceUnit
from app.ontology.unit_candidates import analyze_units
from app.repositories.chunk_repository import PostgresChunkRepository
from app.repositories.concept_graph_repository import Neo4jConceptGraphRepository
from app.repositories.learning_context_repository import DbLearningContextRepository
from app.services.concept_service import ConceptExtractionError, ConceptExtractionService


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


async def _verify_paths(graphs, driver):
    """심화 문제에 쓸 여러 단계 떨어진 개념을 같은 자료 안에서만 찾는다. (AI-API-003, 기획서 6-2)"""
    def graph(document, *links):
        keys = dict.fromkeys(key for source, _, target in links for key in (source, target))
        return ConceptGraph(document, "1", tuple(ConceptNode(k, k, f"{k} 정의", ("8",)) for k in keys),
                            relations=tuple(ConceptRelation(kind, s, t, ("8",)) for s, kind, t in links))

    before, broader, confused = RelationType.PREREQUISITE, RelationType.HIERARCHY, RelationType.CONFUSION
    # a-b-c-d-e로 이어지고 a-f는 바로 이어진다. f도 b를 거쳐 갈 수 있지만 가까운 개념이라 제외한다.
    await graphs.replace_document_graph(graph(
        "60", ("a", before, "b"), ("c", broader, "b"), ("c", confused, "d"), ("d", before, "e"),
        ("a", before, "f"), ("b", before, "f")))
    await graphs.replace_document_graph(graph("61", ("a", before, "b"), ("b", before, "z")))
    context = DbLearningContextRepository(None, driver.session)
    paths = await context.find_paths(["60"], ["a"])
    assert [(p.concept_id, p.related_ids) for p in paths] == [("a", ("b", "c")), ("a", ("b", "c", "d"))]
    assert paths[0].steps == (("a", "PREREQUISITE_OF", "b"), ("c", "BROADER_THAN", "b"))
    assert paths[0].definitions == {"a": "a 정의", "b": "b 정의", "c": "c 정의"}
    assert await context.find_paths(["99"], ["a"]) == []
    assert await context.find_paths([], ["a"]) == []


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
        await _verify_paths(graphs, driver)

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
        # 여기서는 그래프 저장소만 검증한다. 처리 시도 검사는 아래 서비스 경로에서 확인한다.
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

        await _verify_processing_attempts(connection, chunks, graphs, driver)


async def _verify_processing_attempts(connection, chunks, graphs, driver):
    async with connection() as conn:
        await conn.execute("""
            CREATE TABLE tbl_source_processing_attempt (
                source_attempt_id bigint PRIMARY KEY, source_id bigint, stage_code text, status_code text
            );
            INSERT INTO tbl_source_processing_attempt VALUES
                (900, 50, 'CONCEPT_EXTRACTION', 'PROCESSING'),
                (901, 50, 'CONCEPT_EXTRACTION', 'PENDING'),
                (902, 50, 'CONCEPT_EXTRACTION', 'COMPLETED'),
                (903, 51, 'CONCEPT_EXTRACTION', 'PROCESSING'),
                (904, 50, 'INDEXING', 'PROCESSING');
        """)

    class Model:
        async def generate(self, prompt):
            return json.dumps({"concepts": [{"name": "새 개념", "definition": "정의", "chunk_ids": ["8"]}]})

    # 별도 연결로 두 행을 각각 확인한다. 같은 시도만 잠그면 다른 시도의 최초 저장을 막지 못한다.
    lock_queries = (
        "SELECT 1 FROM tbl_source WHERE source_id=50 FOR NO KEY UPDATE NOWAIT",
        "SELECT 1 FROM tbl_source_processing_attempt WHERE source_attempt_id=900 FOR NO KEY UPDATE NOWAIT",
    )

    class FailingWriter:
        async def replace_document_graph(self, graph):
            for query in lock_queries:
                with pytest.raises(LockNotAvailable):
                    async with connection() as conn:
                        await conn.execute(query)
            raise TimeoutError("그래프 저장 실패")

    with pytest.raises(ConceptExtractionError) as failed:
        await ConceptExtractionService(Model(), chunks, FailingWriter()).extract("50", "900")
    assert isinstance(failed.value.__cause__, TimeoutError)
    assert failed.value.status_code == 503
    async with connection() as conn:
        for query in lock_queries:
            cursor = await conn.execute(query)
            assert await cursor.fetchone() == (1,)

    service = ConceptExtractionService(Model(), chunks, graphs)
    # 이전 요청이 모델 응답을 기다리는 사이 Spring이 실패 처리하고 새 시도를 저장한다.
    class SlowModel(Model):
        async def generate(self, prompt):
            async with connection() as conn:
                await conn.execute("""
                    UPDATE tbl_source_processing_attempt SET status_code='FAILED' WHERE source_attempt_id=900;
                    INSERT INTO tbl_source_processing_attempt VALUES (905, 50, 'CONCEPT_EXTRACTION', 'PROCESSING');
                """)
            await service.extract("50", "905")
            return await super().generate(prompt)

    slow = ConceptExtractionService(SlowModel(), chunks, graphs)
    for attempt in ("900", "901", "902", "903", "904", "999"):
        with pytest.raises(ConceptExtractionError) as error:
            await (slow if attempt == "900" else service).extract("50", attempt)
        assert error.value.business_code == "INVALID_INPUT"
    saved = await driver.execute_query("""
        MATCH (d:Document {documentId:'50'})-[:HAS_CONCEPT]->(c)
        RETURN d.sourceAttemptId AS attempt, c.key AS key
    """)
    assert [(r["attempt"], r["key"]) for r in saved.records] == [("905", "새 개념")]

    # Neo4j에 아직 자료가 없는 상태에서 같은 시도의 두 요청이 동시에 저장을 시작한다.
    async with connection() as conn:
        await conn.execute("""
            INSERT INTO tbl_source_locator VALUES (44, 51, 1, NULL, NULL, NULL, NULL);
            INSERT INTO tbl_source_chunk VALUES (10, 44, '빛');
        """)
    barrier = asyncio.Barrier(2)

    class ConcurrentModel:
        async def generate(self, prompt):
            await asyncio.wait_for(barrier.wait(), timeout=10)
            return json.dumps({"concepts": [{"name": "빛", "definition": "정의", "chunk_ids": ["10"]}]})

    concurrent = ConceptExtractionService(ConcurrentModel(), chunks, graphs)
    await asyncio.gather(concurrent.extract("51", "903"), concurrent.extract("51", "903"))
    state = await driver.execute_query("""
        MATCH (d:Document {documentId:'51'})
        OPTIONAL MATCH (d)-[:HAS_CONCEPT]->(c)
        OPTIONAL MATCH (d)-[:HAS_SOURCE_UNIT]->(u)
        RETURN count(DISTINCT d) AS documents, count(c) AS concepts, count(u) AS units
    """)
    assert state.records[0].data() == {"documents": 1, "concepts": 1, "units": 1}
