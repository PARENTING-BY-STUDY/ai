"""AI-API-001 · 원문 분할 및 임베딩 서비스 단위 테스트 (DB·임베딩 호출 없음)"""

import asyncio

import pytest

from app.loaders.file_storage import FileStorage
from app.loaders.source_text import DAMAGED_MESSAGE, SourceLocator, SourceText, UnreadableSourceError
from app.repositories.source_repository import (
    COMPLETED,
    PROCESSING,
    AttemptMismatchError,
    InMemorySourceRepository,
    ProcessingAttempt,
)
from app.services import document_indexing_service as service_module
from app.services.document_indexing_service import (
    EMBEDDING_FAILED_REASON,
    FILE_NOT_FOUND_REASON,
    FILE_READ_FAILED_REASON,
    STORAGE_FAILED_REASON,
    DocumentIndexingError,
    DocumentIndexingService,
)

SOURCE_ID = 50
ATTEMPT_ID = 101
FILE_REF = "a.pdf"


def page(page_no: int, text: str) -> SourceText:
    """테스트용 쪽 텍스트를 만든다."""
    return SourceText(text=text, locator=SourceLocator(page_no=page_no))


class FakeEmbedder:
    """가짜 임베더. 묶음 크기를 기록하고, 텍스트 길이를 벡터로 돌려준다."""

    def __init__(self, fail: bool = False):
        self.fail = fail
        self.batch_sizes: list[int] = []

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.batch_sizes.append(len(texts))
        if self.fail:
            raise ConnectionError("임베딩 서버 응답 없음")
        return [[float(len(text))] for text in texts]


def build(tmp_path, *, file_format="PDF", attempt=None, file_exists=True, embedder=None):
    """서비스와 도구를 만든다. 기본은 자료 50(PDF), 처리 중인 시도 101, 원본 파일 있음."""
    if file_exists:
        (tmp_path / FILE_REF).write_bytes(b"pdf")
    repo = InMemorySourceRepository(
        file_formats={SOURCE_ID: file_format} if file_format else {},
        attempts={ATTEMPT_ID: attempt or ProcessingAttempt(source_id=SOURCE_ID)},
    )
    embedder = embedder or FakeEmbedder()
    return DocumentIndexingService(repo, FileStorage(tmp_path), embedder), repo, embedder


def set_pdf_loader(monkeypatch, loader):
    """PDF 추출을 가짜로 바꾼다. 실제 추출은 test_pdf_loader에서 확인한다."""
    monkeypatch.setitem(service_module._LOADERS, "PDF", loader)


@pytest.fixture(autouse=True)
def two_pages(monkeypatch):
    # 기본 원문: 1쪽, 3쪽 두 쪽
    set_pdf_loader(monkeypatch, lambda data: [page(1, "고려"), page(3, "조선")])


def validate(service):
    return asyncio.run(service.validate_request(str(SOURCE_ID), FILE_REF, str(ATTEMPT_ID)))


def index(service):
    return asyncio.run(service.index_document(str(SOURCE_ID), FILE_REF, str(ATTEMPT_ID), "PDF"))


# ---------- 접수 전 · 정상 (1개) ----------

def test_validate_returns_file_format(tmp_path):
    # 정상 1: 검사를 모두 통과하면 자료 형식을 돌려준다.
    service, _, _ = build(tmp_path)
    assert validate(service) == "PDF"


# ---------- 접수 전 · 거절 (2개) ----------

@pytest.mark.parametrize(
    ("options", "status_code", "business_code"),
    [
        # 자료가 없으면 시도도 없다. 시도(400)보다 자료(404)를 먼저 본다.
        ({"file_format": None, "attempt": ProcessingAttempt(source_id=999)}, 404, "DOCUMENT_NOT_FOUND"),
        ({"attempt": ProcessingAttempt(source_id=SOURCE_ID, status_code=COMPLETED)}, 400, "INVALID_INPUT"),
        ({"file_format": "TXT"}, 422, "AI_INPUT_UNPROCESSABLE"),
        ({"file_exists": False}, 404, "DOCUMENT_NOT_FOUND"),
    ],
    ids=["no-source", "finished-attempt", "unsupported-format", "no-file"],
)
def test_validate_rejects(tmp_path, options, status_code, business_code):
    # 거절 1: 자료 → 시도 → 형식 → 파일 순서로 확인한다.
    service, _, _ = build(tmp_path, **options)

    with pytest.raises(DocumentIndexingError) as error:
        validate(service)

    assert (error.value.status_code, error.value.business_code) == (status_code, business_code)


def test_validate_unavailable_when_tools_fail(tmp_path, monkeypatch):
    # 거절 2: DB 조회나 공유 폴더가 응답하지 않으면 503이다. (Spring이 재시도)
    service, repo, _ = build(tmp_path)

    async def broken(*args):
        raise ConnectionError("DB 연결 실패")

    monkeypatch.setattr(repo, "find_file_format", broken)
    with pytest.raises(DocumentIndexingError) as db_error:
        validate(service)

    service, _, _ = build(tmp_path)
    service.storage = FileStorage(tmp_path / "missing-root")
    with pytest.raises(DocumentIndexingError) as storage_error:
        validate(service)

    assert db_error.value.status_code == storage_error.value.status_code == 503


# ---------- 접수 후 · 정상 (3개) ----------

def test_index_saves_chunks_and_completes(tmp_path):
    # 정상 1: 청크를 원문 순서대로 저장하고 완료를 기록한다.
    service, repo, embedder = build(tmp_path)

    assert index(service) == 2

    assert [chunk.text for chunk, _ in repo.chunks[SOURCE_ID]] == ["고려", "조선"]
    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert embedder.batch_sizes == [2]


def test_skip_when_chunks_exist(tmp_path):
    # 정상 2: 청크가 이미 있으면 임베딩 없이 완료만 기록한다.
    service, repo, embedder = build(tmp_path)
    repo.chunks[SOURCE_ID] = [(page(1, "고려"), [0.1])]

    assert index(service) == 0

    assert repo.attempts[ATTEMPT_ID].status_code == COMPLETED
    assert embedder.batch_sizes == []
    assert len(repo.chunks[SOURCE_ID]) == 1


def test_embed_in_batches_keeping_order(tmp_path, monkeypatch):
    # 정상 3: 220개는 100·100·20개로 나눠 보내고, 벡터는 청크와 같은 순서다.
    set_pdf_loader(monkeypatch, lambda data: [page(n, "가" * n) for n in range(1, 221)])
    service, repo, embedder = build(tmp_path)

    assert index(service) == 220

    assert embedder.batch_sizes == [100, 100, 20]
    # 가짜 벡터 = 텍스트 길이 = 쪽 번호
    assert [(chunk.locator.page_no, vector[0]) for chunk, vector in repo.chunks[SOURCE_ID]] == [
        (n, float(n)) for n in range(1, 221)
    ]


# ---------- 접수 후 · 실패 (3개) ----------

def unreadable(data):
    raise UnreadableSourceError(DAMAGED_MESSAGE)


@pytest.mark.parametrize(
    ("breakage", "status_code", "business_code", "reason"),
    [
        ("file-deleted", 404, "DOCUMENT_NOT_FOUND", FILE_NOT_FOUND_REASON),
        ("root-missing", 503, "AI_SERVICE_UNAVAILABLE", FILE_READ_FAILED_REASON),
        ("unreadable", 422, "AI_INPUT_UNPROCESSABLE", DAMAGED_MESSAGE),
        ("embedding", 503, "AI_SERVICE_UNAVAILABLE", EMBEDDING_FAILED_REASON),
        ("save", 503, "AI_SERVICE_UNAVAILABLE", STORAGE_FAILED_REASON),
    ],
)
def test_index_fails_by_stage(tmp_path, monkeypatch, caplog, breakage, status_code, business_code, reason):
    # 실패 1: 단계별로 정해 둔 코드와 사유를 낸다. 실패 기록은 worker 몫이라 시도 행은 그대로다.
    service, repo, _ = build(tmp_path, embedder=FakeEmbedder(fail=breakage == "embedding"))
    if breakage == "file-deleted":
        (tmp_path / FILE_REF).unlink()
    elif breakage == "root-missing":
        service.storage = FileStorage(tmp_path / "missing-root")
    elif breakage == "unreadable":
        set_pdf_loader(monkeypatch, unreadable)
    elif breakage == "save":
        async def broken(*args):
            raise ConnectionError("DB 연결 실패")
        monkeypatch.setattr(repo, "save_chunks", broken)

    with pytest.raises(DocumentIndexingError) as error:
        index(service)

    assert (error.value.status_code, error.value.business_code, error.value.reason) == (
        status_code, business_code, reason
    )
    assert SOURCE_ID not in repo.chunks
    assert repo.attempts[ATTEMPT_ID].status_code == PROCESSING
    # 로그에 원문이 남지 않는다.
    assert "고려" not in caplog.text


@pytest.mark.parametrize("chunks_exist", [True, False], ids=["skip", "save"])
def test_attempt_mismatch_passes_through(tmp_path, chunks_exist):
    # 실패 2: 시도가 맞지 않으면 503으로 바꾸지 않고 그대로 올린다. (기록·콜백 없음)
    service, repo, _ = build(tmp_path, attempt=ProcessingAttempt(source_id=SOURCE_ID, status_code=COMPLETED))
    if chunks_exist:
        repo.chunks[SOURCE_ID] = [(page(1, "고려"), [0.1])]

    with pytest.raises(AttemptMismatchError):
        index(service)


def test_unexpected_error_passes_through(tmp_path, monkeypatch):
    # 실패 3: 정해 두지 않은 오류(코드 버그)는 감싸지 않는다. worker가 INTERNAL_SERVER_ERROR로 기록한다.
    def buggy(data):
        raise TypeError("버그")

    set_pdf_loader(monkeypatch, buggy)
    service, _, _ = build(tmp_path)

    with pytest.raises(TypeError):
        index(service)