"""AI-API-002 · 개념 그래프 저장소

추출 결과(ConceptGraph)를 공통 자료 단위로 저장한다. 그래프 모양은 app/ontology/concept_graph.py 참고.

아직 Neo4j 인스턴스가 없으므로 인터페이스와 메모리 구현만 둔다.
Neo4j 구현을 추가할 때 지킬 점:
- 같은 documentId의 기존 결과를 지우고 새 결과를 쓰는 작업을 한 트랜잭션으로 묶는다.
  Spring이 실패 단계부터 재시도(DOC-009)하므로 같은 자료가 여러 번 들어와도 결과가 중복되면 안 된다.
- 관계 타입은 RelationType.neo4j_type / RuleKind.neo4j_type의 고정 값만 Cypher에 넣는다.
  (관계 타입은 파라미터로 바인딩할 수 없어서 문자열로 조립해야 하므로 외부 값을 넣지 않는다.)
"""

from typing import Protocol

from app.ontology.concept_graph import ConceptGraph


class ConceptGraphRepository(Protocol):
    async def replace_document_graph(self, graph: ConceptGraph) -> None:
        """graph.document_id의 기존 추출 결과를 지우고 graph로 바꾼다(멱등 저장)."""
        ...


class InMemoryConceptGraphRepository:
    """DB 없이 개발·테스트할 때 쓰는 메모리 구현. 저장 결과를 바로 꺼내 확인할 수 있다."""

    def __init__(self):
        self._graphs: dict[str, ConceptGraph] = {}

    async def replace_document_graph(self, graph: ConceptGraph) -> None:
        # ConceptGraph는 불변(frozen) 객체라 그대로 보관해도 밖에서 바뀌지 않는다.
        self._graphs[graph.document_id] = graph

    def get(self, document_id: str) -> ConceptGraph | None:
        """테스트 확인용 조회."""
        return self._graphs.get(document_id)
