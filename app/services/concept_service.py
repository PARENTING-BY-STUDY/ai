"""AI-API-002 · 개념 및 관계 추출 처리 순서

1. PostgreSQL에서 원문 청크와 제목 조회
2. 청크를 글자 수 기준으로 묶어 LLM 호출 (묶음마다 1번, 형식 오류면 재요청)
3. 출력 검증·병합 (validators)
4. 원 단원 구성과 분할·통합 후보 계산 (ontology/source_units.py, ontology/unit_candidates.py)
5. 개념 추출 시도가 처리 중일 때만 Neo4j에 자료 단위로 교체 저장
6. 개념 수·관계 수 응답

전체 재시도는 Spring이 DOC-009(실패 단계부터 최대 3회)로 관리한다.
여기서는 LLM이 형식만 틀린 경우에 한해 짧게 다시 묻는다.
"""

from collections.abc import Sequence
from dataclasses import replace
from typing import Protocol

from app.core.logging import logger
from app.ontology.source_units import build_source_units
from app.ontology.unit_candidates import analyze_units
from app.prompts.concept.extraction import (
    PROMPT_VERSION,
    RETRY_SUFFIX,
    build_extraction_prompt,
)
from app.repositories.chunk_repository import ChunkRepository, SourceChunk
from app.repositories.concept_graph_repository import ConceptGraphRepository
from app.schemas.concept import ConceptExtractionResponse, LlmExtractionOutput
from app.validators.concept_validator import (
    LlmOutputFormatError,
    build_concept_graph,
    parse_llm_output,
)

# 이전 묶음의 개념명은 최대 100자씩이다. 긴 문서에서도 추가 입력량을 제한한다. (AI-API-002)
MAX_CONTEXT_CONCEPTS = 16


class TextGenerator(Protocol):
    """LLM 호출 인터페이스. app/clients/llm_client.py의 LlmClient가 이 형태를 따른다.

    테스트에서는 같은 메서드를 가진 가짜 객체를 넣어 실제 OpenAI 호출 없이 검증한다.
    """

    async def generate(self, prompt: str) -> str: ...


class ConceptExtractionError(Exception):
    """명세의 오류 응답 하나에 대응한다. 라우터가 { statusCode, businessCode, message }로 바꾼다."""

    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    # 명세(AI-API-002 오류 응답 표)의 메시지를 그대로 쓴다.
    @classmethod
    def document_not_found(cls):
        return cls(404, "DOCUMENT_NOT_FOUND", "자료를 찾을 수 없습니다.")

    @classmethod
    def unprocessable(cls):
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.")

    @classmethod
    def unavailable(cls):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.")


def batch_chunks(chunks: Sequence[SourceChunk], max_chars: int) -> list[list[SourceChunk]]:
    """청크를 원문 순서대로 max_chars 이하 묶음으로 나눈다.

    한 번에 전부 보내면 모델 입력 한도를 넘거나 응답이 잘릴 수 있어 나눈다.
    청크 하나가 max_chars보다 길면 자르지 않고 그 청크만 따로 보낸다(원문 위치 보존).
    """
    batches: list[list[SourceChunk]] = []
    current: list[SourceChunk] = []
    size = 0
    for chunk in chunks:
        length = len(chunk.content)
        if current and size + length > max_chars:
            batches.append(current)
            current, size = [], 0
        current.append(chunk)
        size += length
    if current:
        batches.append(current)
    return batches


class ConceptExtractionService:
    def __init__(
        self,
        llm: TextGenerator,
        chunks: ChunkRepository,
        graphs: ConceptGraphRepository,
        *,
        max_batch_chars: int = 12_000,
        format_retries: int = 1,
    ):
        self.llm = llm
        self.chunks = chunks
        self.graphs = graphs
        self.max_batch_chars = max_batch_chars
        # 형식 오류 시 추가로 다시 묻는 횟수. 너무 늘리면 Spring 쪽 재시도와 겹쳐 비용만 커진다.
        self.format_retries = format_retries

    async def extract(self, document_id: str, source_attempt_id: str) -> ConceptExtractionResponse:
        # ---------- 1) 청크 조회 ----------
        try:
            chunks = await self.chunks.find_chunks(document_id)
        except Exception as error:
            # DB 연결 실패 등. 원인은 로그로 남기고 응답은 명세의 503으로 통일한다.
            logger.exception("청크 조회 실패 documentId=%s", document_id)
            raise ConceptExtractionError.unavailable() from error
        if chunks is None:
            raise ConceptExtractionError.document_not_found()
        # 공백뿐인 청크는 LLM에 보내 봐야 개념이 나오지 않으므로 뺀다.
        chunks = [chunk for chunk in chunks if chunk.content.strip()]
        if not chunks:
            raise ConceptExtractionError.unprocessable()

        # ---------- 2) 묶음별 LLM 호출 ----------
        outputs = []
        recent_names: list[str] = []
        for batch in batch_chunks(chunks, self.max_batch_chars):
            output = await self._extract_batch(batch, recent_names)
            # 다른 묶음에 실제로 존재하는 ID라도 모델이 읽지 않은 청크를 근거로 인정하지 않는다.
            batch_ids = {chunk.chunk_id for chunk in batch}
            for item in (*output.concepts, *output.relations, *output.rules):
                item.chunk_ids = [key for key in item.chunk_ids if key in batch_ids]
            # 단원 경계도 같은 기준이다. 읽지 않은 청크에서 단원이 시작한다고 표시할 수 없다.
            output.sections = [s for s in output.sections if s.start_chunk_id.strip() in batch_ids]
            outputs.append(output)
            names = [concept.name for concept in output.concepts if concept.chunk_ids]
            recent_names = list(dict.fromkeys(recent_names + names))[-MAX_CONTEXT_CONCEPTS:]

        # ---------- 3) 검증·병합 ----------
        result = build_concept_graph(
            document_id, source_attempt_id, outputs, {chunk.chunk_id for chunk in chunks}
        )
        if result.graph.concept_count == 0:
            # 원문은 있지만 근거 있는 개념을 하나도 못 뽑았다 → 명세의 422
            raise ConceptExtractionError.unprocessable()

        # ---------- 4) 원 단원과 분할·통합 후보 ----------
        # 후보는 제안이다. 소주제 구성과 순서는 Spring이 확정한다. (DOC-API-013)
        units = build_source_units(chunks, [s for output in outputs for s in output.sections])
        analysis = analyze_units(units, result.graph.concepts, result.graph.relations)
        graph = replace(result.graph, source_units=analysis.units, unit_candidates=analysis.candidates)

        # ---------- 5) 저장 ----------
        try:
            async with self.chunks.processing_attempt(document_id, source_attempt_id) as active:
                if not active:
                    raise ConceptExtractionError(400, "INVALID_INPUT", "입력값을 확인해 주세요.")
                await self.graphs.replace_document_graph(graph)
        except ConceptExtractionError:
            raise
        except Exception as error:
            logger.exception("개념 그래프 저장 실패 documentId=%s", document_id)
            raise ConceptExtractionError.unavailable() from error

        # 사용자 원문·개념 이름은 남기지 않고 개수만 기록한다.
        logger.info(
            "개념 추출 완료 documentId=%s attempt=%s prompt=%s concepts=%d relations=%d rules=%d "
            "units=%d candidates=%d dropped=%d",
            document_id, source_attempt_id, PROMPT_VERSION, graph.concept_count,
            graph.relation_count, len(graph.rules), len(graph.source_units),
            len(graph.unit_candidates), result.dropped,
        )
        # 응답 형식은 명세 그대로 유지한다. 단원과 후보는 Neo4j에서 조회한다.
        return ConceptExtractionResponse(
            document_id=document_id,
            concept_count=graph.concept_count,
            relation_count=graph.relation_count,
        )

    async def _extract_batch(self, batch: list[SourceChunk], previous_names: list[str]) -> LlmExtractionOutput:
        prompt = build_extraction_prompt(batch, previous_names)
        for attempt in range(self.format_retries + 1):
            try:
                raw = await self.llm.generate(prompt if attempt == 0 else prompt + RETRY_SUFFIX)
            except Exception as error:
                # 시간 초과·네트워크 오류·키 오류 등. 여기서 재시도하지 않고 Spring 재시도(DOC-009)에 맡긴다.
                logger.warning("LLM 호출 실패: %s", type(error).__name__)
                raise ConceptExtractionError.unavailable() from error
            try:
                return parse_llm_output(raw)
            except LlmOutputFormatError as error:
                logger.warning("LLM 출력 형식 오류(%d회째): %s", attempt + 1, error)
        # 다시 물어도 형식이 틀리면 AI 응답을 받지 못한 것으로 본다.
        raise ConceptExtractionError.unavailable()
