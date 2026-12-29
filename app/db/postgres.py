from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool


def create_pool(url: str) -> AsyncConnectionPool:
    # 동시 요청 시 DB 연결 대기 완화 (풀당 최대 10개)
    return AsyncConnectionPool(url, open=False, min_size=1, max_size=10, configure=register_vector_async)
