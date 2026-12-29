from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool


def create_pool(url: str) -> AsyncConnectionPool:
    # 동시 요청 대기 방지 (최대 10개 연결)
    return AsyncConnectionPool(url, open=False, min_size=1, max_size=10, configure=register_vector_async)
