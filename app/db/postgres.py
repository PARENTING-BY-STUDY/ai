from pgvector.psycopg import register_vector_async
from psycopg_pool import AsyncConnectionPool


def create_pool(url: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(url, open=False, min_size=1, configure=register_vector_async)
