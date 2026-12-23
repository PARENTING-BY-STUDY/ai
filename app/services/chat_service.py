"""AI-API-005 · 학습 근거 검색과 일상 대화 생성."""

import math
from typing import Protocol

from app.core.logging import logger
from app.prompts.chat.generation import build_chat_prompt
from app.repositories.chat_context_repository import ChatChunk, ChatContextRepository, GraphFact
from app.schemas.chat import ChatRequest, ChatResponse
from app.validators.chat_validator import is_forbidden, parse_chat_output, validate_citations

_VECTOR_LIMIT = 6
_GRAPH_CHUNK_LIMIT = 6

_UNKNOWN = {
    "DEPRESSED": "미안해, 아빠. 자료에서 확실한 근거를 찾지 못했어.",
    "ANGRY": "아빠, 자료에서 찾지 못했어. 확실하지 않은 건 말하고 싶지 않아.",
    "HAPPY": "아빠, 자료에서 확실한 근거를 찾지 못했어! 다른 질문도 함께 알아보자.",
    "NEUTRAL": "아빠, 자료에서 확실한 근거를 찾지 못해서 잘 모르겠어.",
}
_REDIRECT = {
    "DEPRESSED": "아빠, 그 이야기보다는 마을 이야기를 나누면 좋겠어.",
    "ANGRY": "아빠, 그 이야기는 그만하고 마을 이야기나 하자.",
    "HAPPY": "아빠, 다른 이야기를 하자! 우리 마을 소식은 어때?",
    "NEUTRAL": "아빠, 그 화제보다는 마을 소식이나 공부 이야기를 해 볼까?",
}


class TextGenerator(Protocol):
    async def generate(self, prompt: str) -> str: ...


class QueryEmbedder(Protocol):
    async def embed_query(self, text: str) -> list[float]: ...


class ChatError(Exception):
    def __init__(self, status_code: int, business_code: str, message: str):
        super().__init__(business_code)
        self.status_code = status_code
        self.business_code = business_code
        self.message = message

    @classmethod
    def unavailable(cls):
        return cls(503, "AI_SERVICE_UNAVAILABLE", "AI 응답을 받지 못했습니다. 잠시 후 다시 시도해 주세요.")

    @classmethod
    def unprocessable(cls):
        return cls(422, "AI_INPUT_UNPROCESSABLE", "AI가 처리할 수 없는 입력입니다.")


class ChatService:
    def __init__(
        self,
        llm: TextGenerator | None,
        embedder: QueryEmbedder | None,
        repository: ChatContextRepository | None,
        *, fake_llm: bool = False,
    ):
        self.llm = llm
        self.embedder = embedder
        self.repository = repository
        self.fake_llm = fake_llm

    async def respond(self, request: ChatRequest) -> ChatResponse:
        study = request.topic_card == "STUDY"
        # 공부 질문의 금지 화제 여부는 원문과 질문의 맥락으로 판단한다.
        if not study and is_forbidden(request.question):
            return ChatResponse(answer=_REDIRECT[request.emotion], sources=[])
        # 빈 허용 자료는 전체 조회가 아니다. (DEC-AI-008)
        if study and not request.document_ids:
            return ChatResponse(answer=_UNKNOWN[request.emotion], sources=[])

        chunks: list[ChatChunk] = []
        facts: list[GraphFact] = []
        if study and not self.fake_llm:
            if self.llm is None or self.embedder is None or self.repository is None:
                raise ChatError.unavailable()
            chunks, facts = await self._retrieve(request)
            if not chunks:
                return ChatResponse(answer=_UNKNOWN[request.emotion], sources=[])

        if self.llm is None:
            raise ChatError.unavailable()
        try:
            raw = await self.llm.generate(build_chat_prompt(request, chunks, facts))
            if self.fake_llm and raw == "개발용 모의 응답입니다.":
                return ChatResponse(answer=raw, sources=[])
            output = parse_chat_output(raw)
        except Exception as exc:
            # 동일 질문 재시도는 Spring 담당이다. 모델 출력이나 질문은 로그에 남기지 않는다.
            logger.warning("챗봇 모델 응답 실패: %s", type(exc).__name__)
            raise ChatError.unavailable() from exc

        if output.outcome == "UNPROCESSABLE":
            raise ChatError.unprocessable()
        if output.outcome == "REDIRECT" or (not study and is_forbidden(output.answer)):
            return ChatResponse(answer=_REDIRECT[request.emotion], sources=[])
        if output.outcome == "UNKNOWN":
            return ChatResponse(answer=_UNKNOWN[request.emotion], sources=[])

        if not study:
            return ChatResponse(answer=output.answer.strip(), sources=[])
        sources = validate_citations(output.citations, chunks, set(request.document_ids))
        if not sources:
            return ChatResponse(answer=_UNKNOWN[request.emotion], sources=[])
        return ChatResponse(answer=output.answer.strip(), sources=sources)

    async def _retrieve(self, request: ChatRequest) -> tuple[list[ChatChunk], list[GraphFact]]:
        allowed = set(request.document_ids)
        try:
            embedding = await self.embedder.embed_query(request.question)
            if not embedding or not all(math.isfinite(value) for value in embedding) or not any(embedding):
                raise ValueError("유효하지 않은 검색 벡터")
            seeds = await self.repository.find_similar(request.document_ids, embedding, _VECTOR_LIMIT)
            chunks = {
                (chunk.document_id, chunk.chunk_id): chunk for chunk in seeds
                if chunk.document_id in allowed and chunk.content.strip()
            }
            if not chunks:
                return [], []
            facts = await self.repository.find_graph_facts(request.document_ids, list(chunks.values()))
            facts = [fact for fact in facts if fact.document_id in allowed]
            # 그래프가 가리키는 청크도 허용 자료와 함께 다시 조회하며 검색량을 제한한다.
            pairs = list(dict.fromkeys(
                (fact.document_id, chunk_id) for fact in facts for chunk_id in fact.chunk_ids
                if (fact.document_id, chunk_id) not in chunks
            ))[:_GRAPH_CHUNK_LIMIT]
            if pairs:
                requested = set(pairs)
                expanded = await self.repository.find_chunks(request.document_ids, pairs)
                for chunk in expanded:
                    key = (chunk.document_id, chunk.chunk_id)
                    if key in requested and chunk.document_id in allowed and chunk.content.strip():
                        chunks[key] = chunk
            # 근거가 실제로 확보된 개념 관계만 모델에 전달한다.
            verified_facts = [
                GraphFact(f.document_id, f.kind, f.source, f.target,
                          tuple(c for c in f.chunk_ids if (f.document_id, c) in chunks))
                for f in facts if any((f.document_id, c) in chunks for c in f.chunk_ids)
            ]
            return list(chunks.values()), verified_facts
        except Exception as exc:
            logger.warning("챗봇 근거 검색 실패: %s", type(exc).__name__)
            raise ChatError.unavailable() from exc
