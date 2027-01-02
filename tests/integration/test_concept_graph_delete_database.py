"""개념 그래프 삭제 실DB 검증. RUN_CONCEPT_DB_TESTS=1일 때 일회용 Docker DB만 사용한다."""

import asyncio
import os
from dataclasses import replace

import pytest

from app.ontology.concept_graph import ConceptRule, RuleKind
from app.repositories.concept_graph_delete_repository import Neo4jConceptGraphDeleteRepository
from app.repositories.concept_graph_query_repository import Neo4jConceptGraphQueryRepository
from app.repositories.concept_graph_repository import Neo4jConceptGraphRepository
from tests.integration.test_concept_graph_database import make_graph, neo4j_server, run  # noqa: F401

pytestmark = pytest.mark.skipif(os.getenv("RUN_CONCEPT_DB_TESTS") != "1", reason="일회용 Docker DB 선택 실행")


def graph_with_rules(document_id, attempt_id="101", chunk_prefix=""):
    """개념 a에 조건·예외가 1개씩 있는 그래프. chunk_prefix로 자료별 청크 구분"""
    graph = make_graph(document_id, attempt_id)
    concepts = tuple(
        replace(c, chunk_ids=tuple(chunk_prefix + chunk for chunk in c.chunk_ids)) for c in graph.concepts
    )
    rules = (
        ConceptRule("a", RuleKind.CONDITION, "조건", ("1",)),
        ConceptRule("a", RuleKind.EXCEPTION, "예외", ("1",)),
    )
    return replace(graph, concepts=concepts, rules=rules)


async def count_nodes(driver):
    records, _, _ = await driver.execute_query("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS count")
    return {record["label"]: record["count"] for record in records}


async def clear(driver):
    await driver.execute_query("MATCH (n) DETACH DELETE n")


def test_delete_removes_every_node(neo4j_server):  # noqa: F811
    async def scenario(driver):
        await clear(driver)
        await Neo4jConceptGraphRepository(driver.session).replace_document_graph(graph_with_rules("50"))
        assert set(await count_nodes(driver)) == {
            "Document", "Concept", "Chunk", "Rule", "SourceUnit", "UnitCandidate",
        }

        await Neo4jConceptGraphDeleteRepository(driver.session).delete_document_graph("50")

        assert await count_nodes(driver) == {}

    run(neo4j_server, scenario)


def test_delete_keeps_other_document(neo4j_server):  # noqa: F811
    async def scenario(driver):
        await clear(driver)
        saved = Neo4jConceptGraphRepository(driver.session)
        query = Neo4jConceptGraphQueryRepository(driver.session)
        await saved.replace_document_graph(graph_with_rules("51", chunk_prefix="9"))
        nodes, graph = await count_nodes(driver), await query.find_graph("51")
        await saved.replace_document_graph(graph_with_rules("50"))

        await Neo4jConceptGraphDeleteRepository(driver.session).delete_document_graph("50")

        assert await count_nodes(driver) == nodes
        assert await query.find_graph("51") == graph

    run(neo4j_server, scenario)


def test_delete_keeps_chunk_used_by_other_document(neo4j_server):  # noqa: F811
    async def scenario(driver):
        await clear(driver)
        saved = Neo4jConceptGraphRepository(driver.session)
        # 두 자료가 같은 청크 1~3을 근거로 사용
        await saved.replace_document_graph(graph_with_rules("50"))
        await saved.replace_document_graph(graph_with_rules("51"))

        await Neo4jConceptGraphDeleteRepository(driver.session).delete_document_graph("50")

        assert (await count_nodes(driver))["Chunk"] == 3

    run(neo4j_server, scenario)


def test_delete_without_graph_and_twice(neo4j_server):  # noqa: F811
    async def scenario(driver):
        await clear(driver)
        repository = Neo4jConceptGraphDeleteRepository(driver.session)
        await repository.delete_document_graph("99")
        await Neo4jConceptGraphRepository(driver.session).replace_document_graph(graph_with_rules("50"))

        await repository.delete_document_graph("50")
        await repository.delete_document_graph("50")

        assert await count_nodes(driver) == {}

    run(neo4j_server, scenario)


def test_delete_rolls_back_on_failure(neo4j_server):  # noqa: F811
    async def scenario(driver):
        await clear(driver)
        await Neo4jConceptGraphRepository(driver.session).replace_document_graph(graph_with_rules("50"))
        nodes = await count_nodes(driver)

        async def fail_after_delete(tx):
            await Neo4jConceptGraphDeleteRepository._delete(tx, "50")
            raise RuntimeError("삭제 직후 실패")

        async with driver.session() as session:
            with pytest.raises(RuntimeError):
                await session.execute_write(fail_after_delete)

        assert await count_nodes(driver) == nodes

    run(neo4j_server, scenario)


def test_delete_waits_for_concurrent_save(neo4j_server):  # noqa: F811
    """저장과 삭제가 겹쳐도 자료에서 떨어진 노드가 남지 않는다."""

    async def scenario(driver):
        saved = Neo4jConceptGraphRepository(driver.session)
        repository = Neo4jConceptGraphDeleteRepository(driver.session)
        for _ in range(10):
            await clear(driver)
            await saved.replace_document_graph(graph_with_rules("50"))
            expected = await count_nodes(driver)
            await asyncio.gather(
                saved.replace_document_graph(graph_with_rules("50", "102")),
                repository.delete_document_graph("50"),
            )
            # 저장이 나중이면 전체가 남고, 삭제가 나중이면 아무것도 남지 않는다.
            assert await count_nodes(driver) in ({}, expected)

    run(neo4j_server, scenario)
