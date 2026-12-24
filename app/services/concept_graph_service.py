"""AI-API-009 · 개념 분석 결과 조회 서비스"""

from collections import Counter

from neo4j.exceptions import DriverError, Neo4jError
from pydantic import ValidationError

from app.core.logging import logger
from app.repositories.concept_graph_query_repository import ConceptGraphChangedError, ConceptGraphQueryRepository
from app.schemas.concept_graph import ConceptGraphResponse, UnitCandidateItem


class ConceptGraphError(Exception):
    """명세 오류 응답 1건"""

    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    @classmethod
    def document_not_found(cls):
        return cls(404, "DOCUMENT_NOT_FOUND", "자료를 찾을 수 없습니다.")

    @classmethod
    def corrupted(cls):
        return cls(500, "INTERNAL_SERVER_ERROR", "서버 내부 오류가 발생했습니다.")

    @classmethod
    def unavailable(cls):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.")

class ConceptGraphService:
    def __init__(self, graphs: ConceptGraphQueryRepository):
        self._graphs = graphs

    async def get_graph(self, document_id: str) -> ConceptGraphResponse:
        """검증된 분석 결과 조회"""
        try:
            graph = await self._graphs.find_graph(document_id)
        except (ConceptGraphChangedError, DriverError, Neo4jError) as error:
            logger.warning("개념 분석 결과 조회 실패 documentId=%s error=%s", document_id, type(error).__name__)
            raise ConceptGraphError.unavailable() from error
        except ValidationError as error:
            # 오류 문구에 개념 이름이 포함되어 개수만 기록
            logger.error("개념 분석 결과 형식 오류 documentId=%s count=%d", document_id, error.error_count())
            raise ConceptGraphError.corrupted() from None

        if graph is None or not graph.concepts:
            raise ConceptGraphError.document_not_found()

        violations = _find_violations(graph)
        if violations:
            logger.error("개념 분석 결과 규칙 위반 documentId=%s violations=%s", document_id, violations)
            raise ConceptGraphError.corrupted()
        return graph


def _find_violations(graph: ConceptGraphResponse) -> dict[str, int]:
    """규칙별 위반 개수. 위반이 없으면 빈 dict"""
    concept_keys = [concept.key for concept in graph.concepts]
    known = set(concept_keys)
    concepts_by_unit = {unit.key: unit.concept_keys for unit in graph.source_units}
    # 개념별 등장 횟수 (단원, 분할·통합 제안)
    in_units = Counter(key for unit in graph.source_units for key in unit.concept_keys)
    in_candidates = Counter(key for candidate in graph.unit_candidates for key in candidate.concept_keys)

    counts = {
        # 개념 키 중복
        "duplicate_concept": len(concept_keys) - len(known),
        # 단원 1개에만 속하지 않은 개념
        "concept_unit_mismatch": sum(in_units[key] != 1 for key in known),
        # 개념 목록에 없는 단원·제안의 개념
        "unknown_concept": len((in_units.keys() | in_candidates.keys()) - known),
        # 개념 목록에 없는 선행 관계
        "unknown_prerequisite": sum(not {p.before_key, p.after_key} <= known for p in graph.prerequisites),
        # 개념 목록에 없는 상하위·혼동 관계 (DOC-011)
        # known은 이 자료의 개념 키 전체다. 관계의 두 키가 모두 known 안에 있어야(<=) 정상이다.
        # 목록에 없는 키를 보내면 받는 쪽이 개념 이름을 찾지 못하므로, 선행 관계와 똑같이 저장 오류로 본다.
        "unknown_hierarchy": sum(not {h.broader_key, h.narrower_key} <= known for h in graph.hierarchies),
        "unknown_confusion": sum(not {c.first_key, c.second_key} <= known for c in graph.confusions),
        # 비어 있거나 대상 단원을 벗어난 제안
        "invalid_candidate": sum(_is_invalid_candidate(c, concepts_by_unit) for c in graph.unit_candidates),
        # 여러 제안에 겹친 개념
        "overlapping_candidate": sum(count > 1 for count in in_candidates.values()),
    }
    return {rule: count for rule, count in counts.items() if count}
    

def _is_invalid_candidate(candidate: UnitCandidateItem, concepts_by_unit: dict[str, list[str]]) -> bool:
    """잘못된 단원 분할·통합 제안이면 True"""
    # 제안 대상 단원의 개념 목록
    allowed = {key for unit_key in candidate.unit_keys for key in concepts_by_unit.get(unit_key, [])}
    return not candidate.concept_keys or not set(candidate.concept_keys) <= allowed  