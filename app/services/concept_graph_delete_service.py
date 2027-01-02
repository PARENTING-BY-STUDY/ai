"""개념 그래프 삭제 서비스 (DOC-API-002)"""

from neo4j.exceptions import DriverError, Neo4jError

from app.core.logging import logger
from app.repositories.concept_graph_delete_repository import ConceptGraphDeleteRepository
from app.services.concept_graph_service import ConceptGraphError


class ConceptGraphDeleteService:
    def __init__(self, graphs: ConceptGraphDeleteRepository):
        self._graphs = graphs

    async def delete_graph(self, document_id: str) -> None:
        """자료의 그래프 삭제. Neo4j 연결 실패 시 503 반환, 재시도는 backend에서 처리"""
        try:
            await self._graphs.delete_document_graph(document_id)
        except (DriverError, Neo4jError) as error:
            logger.warning("개념 그래프 삭제 실패 documentId=%s error=%s", document_id, type(error).__name__)
            raise ConceptGraphError.unavailable() from error
        logger.info("개념 그래프 삭제 완료 documentId=%s", document_id)