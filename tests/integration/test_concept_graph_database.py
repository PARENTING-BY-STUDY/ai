"""AI-API-009 조회 실DB 검증. RUN_CONCEPT_DB_TESTS=1일 때 일회용 Docker DB만 사용한다."""

import asyncio
import os
import secrets

import pytest
from neo4j import AsyncGraphDatabase
from neo4j.exceptions import ServiceUnavailable

from app.ontology.concept_graph import ConceptGraph, ConceptNode, ConceptRelation, RelationType
from app.ontology.source_units import SourceUnit
from app.ontology.unit_candidates import analyze_units
from app.repositories.concept_graph_query_repository import (
    ConceptGraphChangedError,
    Neo4jConceptGraphQueryRepository,
)
from app.repositories.concept_graph_repository import Neo4jConceptGraphRepository
from tests.integration.test_concept_databases import _database

pytestmark = pytest.mark.skipif(os.getenv("RUN_CONCEPT_DB_TESTS") != "1", reason="일회용 Docker DB 선택 실행")


@pytest.fixture(scope="module")
def neo4j_server():
    password = secrets.token_hex(16)
    with _database("neo4j:5.26-community", 7687, "NEO4J_AUTH", f"neo4j/{password}") as port:
        yield f"bolt://127.0.0.1:{port}", password


def run(server, scenario):
    uri, password = server

    async def main():
        async with AsyncGraphDatabase.driver(uri, auth=("neo4j", password), connection_timeout=3) as driver:
            for attempt in range(60):
                try:
                    await driver.verify_connectivity()
                    break
                except (ServiceUnavailable, OSError):
                    if attempt == 59:
                        raise
                    await asyncio.sleep(1)
            await scenario(driver)

    asyncio.run(main())


def make_graph(document_id, attempt_id):
    """1장 개념 5개(분할), 2·3장 개념 1개씩(통합). 학습 순서는 키의 역순"""
    chunk_of = {"a": "1", "b": "1", "c": "1", "d": "1", "e": "1", "f": "2", "g": "3"}
    concepts = tuple(ConceptNode(key, f"개념 {key}", "정의", (chunk,)) for key, chunk in chunk_of.items())
    before, broader, confused = RelationType.PREREQUISITE, RelationType.HIERARCHY, RelationType.CONFUSION
    relations = tuple(ConceptRelation(kind, source, target, ("1",)) for source, kind, target in [
        ("e", before, "d"), ("d", before, "c"), ("c", before, "b"), ("b", before, "a"), ("g", before, "f"),
        ("a", broader, "f"), ("a", confused, "g"),
    ])
    units = (
        SourceUnit("unit-1", 1, "1장", ("1",)),
        SourceUnit("unit-2", 2, "2장", ("2",)),
        SourceUnit("unit-3", 3, "제목 없음 3", ("3",), title_missing=True),
    )
    analysis = analyze_units(units, concepts, relations)
    return ConceptGraph(document_id, attempt_id, concepts, relations,
                        source_units=analysis.units, unit_candidates=analysis.candidates)


def test_find_graph_returns_saved_result(neo4j_server):
    async def scenario(driver):
        saved = Neo4jConceptGraphRepository(driver.session)
        await saved.replace_document_graph(make_graph("50", "101"))
        # 다른 자료의 결과는 섞이지 않아야 한다.
        await saved.replace_document_graph(make_graph("51", "201"))

        graph = await Neo4jConceptGraphQueryRepository(driver.session).find_graph("50")

        assert (graph.document_id, graph.source_attempt_id) == ("50", "101")
        assert [(c.key, c.name) for c in graph.concepts] == [(key, f"개념 {key}") for key in "abcdefg"]
        # 상하위·혼동 관계 제외
        assert [(p.before_key, p.after_key) for p in graph.prerequisites] == [
            ("b", "a"), ("c", "b"), ("d", "c"), ("e", "d"), ("g", "f"),
        ]
        assert [(u.key, u.title, u.title_missing, u.concept_keys) for u in graph.source_units] == [
            ("unit-1", "1장", False, ["e", "d", "c", "b", "a"]),
            ("unit-2", "2장", False, ["f"]),
            ("unit-3", "제목 없음 3", True, ["g"]),
        ]
        assert [(c.reason_code, c.unit_keys, c.concept_keys) for c in graph.unit_candidates] == [
            ("CONCEPT_OVERFLOW", ["unit-1"], ["e", "d", "c"]),
            ("CONCEPT_OVERFLOW", ["unit-1"], ["b", "a"]),
            ("CONCEPT_SHORTAGE", ["unit-2", "unit-3"], ["g", "f"]),
        ]

    run(neo4j_server, scenario)


def test_find_graph_returns_none_without_result(neo4j_server):
    async def scenario(driver):
        assert await Neo4jConceptGraphQueryRepository(driver.session).find_graph("99") is None

    run(neo4j_server, scenario)


def test_find_graph_detects_replacement(neo4j_server):
    async def scenario(driver):
        saved = Neo4jConceptGraphRepository(driver.session)
        await saved.replace_document_graph(make_graph("60", "101"))
        repository = Neo4jConceptGraphQueryRepository(driver.session)

        class ReplacingTransaction:
            """세 번째 쿼리 직전에 새 결과를 저장하는 트랜잭션"""

            def __init__(self, tx):
                self.tx = tx
                self.count = 0

            async def run(self, query, **parameters):
                self.count += 1
                if self.count == 3:
                    await saved.replace_document_graph(make_graph("60", "102"))
                return await self.tx.run(query, **parameters)

        async def read(tx):
            return await repository._read(ReplacingTransaction(tx), "60")

        async with driver.session() as session:
            with pytest.raises(ConceptGraphChangedError):
                await session.execute_read(read)

        # 다시 조회하면 새 결과
        assert (await repository.find_graph("60")).source_attempt_id == "102"

    run(neo4j_server, scenario)


def test_find_graph_keeps_disconnected_candidate(neo4j_server):
    async def scenario(driver):
        await Neo4jConceptGraphRepository(driver.session).replace_document_graph(make_graph("70", "101"))
        await driver.execute_query("""
            MATCH (:Document {documentId: '70'})-[:HAS_UNIT_CANDIDATE]->(:UnitCandidate {order: 1})
                  -[link:TARGETS|COVERS]->()
            DELETE link
        """)

        graph = await Neo4jConceptGraphQueryRepository(driver.session).find_graph("70")

        assert len(graph.unit_candidates) == 3
        assert (graph.unit_candidates[0].unit_keys, graph.unit_candidates[0].concept_keys) == ([], [])

    run(neo4j_server, scenario)