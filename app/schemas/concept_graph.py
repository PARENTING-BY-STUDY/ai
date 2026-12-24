"""AI-API-009 · 개념 분석 결과 조회 응답"""

from app.ontology.unit_candidates import CandidateReason
from app.schemas.base import CamelModel

class ConceptItem(CamelModel):
    """핵심 개념 1개"""

    # 자료 안에서 유일한 개념 키 (Neo4j Concept.key)
    key: str
    name: str


class PrerequisiteItem(CamelModel):
    """선행 관계 1개. before_key를 먼저 학습"""

    before_key: str
    after_key: str


class HierarchyItem(CamelModel):
    """상하위 관계 1개. broader_key가 narrower_key를 포함하는 더 넓은 개념

    예: 물질대사(broader_key)가 광합성(narrower_key)을 포함한다.
    """

    # 이름 대신 개념 키를 담는다. 화면에 보여 줄 이름은 concepts에서 같은 key를 찾아 얻는다.
    # JSON으로 보낼 때는 CamelModel이 broaderKey, narrowerKey로 바꿔 준다.
    # 더 넓은 개념 (상위)
    broader_key: str
    # 그 안에 포함되는 개념 (하위)
    narrower_key: str


class ConfusionItem(CamelModel):
    """혼동 관계 1개. 학습자가 두 개념을 헷갈리기 쉽다

    방향이 없는 관계라 first·second에는 앞뒤나 상하의 뜻이 없다.
    같은 두 개념은 한 번만 나오므로, 받는 쪽에서는 두 키를 양쪽 방향으로 모두 비교해야 한다.
    """

    # before/after나 broader/narrower처럼 순서가 있는 이름을 쓰면 방향이 있다고 오해할 수 있어 피했다.
    first_key: str
    second_key: str


class SourceUnitItem(CamelModel):
    """자료의 원 단원 1개"""

    # unit_candidates의 unit_keys가 가리키는 값
    key: str
    title: str
    # True면 title은 임시 제목
    title_missing: bool
    # 학습 순서
    concept_keys: list[str]


class UnitCandidateItem(CamelModel):
    """단원 분할·통합 제안 1개 (제안 1개 = 소주제 1개)"""

    # 제안 사유 (Spring Reason과 이름 동일)
    reason_code: CandidateReason
    unit_keys: list[str]
    # 학습 순서
    concept_keys: list[str]


class ConceptGraphResponse(CamelModel):
    """자료 1개의 개념 분석 결과 전체"""

    document_id: str
    # 이 결과를 만든 개념 추출 시도
    source_attempt_id: str
    concepts: list[ConceptItem]
    # 선행 관계만 포함 (커리큘럼 구성에 사용, DOC-API-013)
    prerequisites: list[PrerequisiteItem]
    # 아래 두 관계는 prerequisites에 섞지 않고 따로 보낸다.
    # 섞으면 커리큘럼이 "먼저 배울 순서"로 잘못 읽을 수 있기 때문이다.
    # 상하위 관계. 없으면 빈 목록 (정리 노트의 이전 단원 연결에 사용, DOC-011)
    hierarchies: list[HierarchyItem]
    # 혼동 관계. 없으면 빈 목록 (정리 노트의 이전 단원 연결에 사용, DOC-011)
    confusions: list[ConfusionItem]
    # 원문 순서
    source_units: list[SourceUnitItem]
    # 제안이 없으면 빈 목록
    unit_candidates: list[UnitCandidateItem]