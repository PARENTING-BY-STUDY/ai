from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """환경변수가 .env보다 우선하며 키와 비밀번호는 출력에서 숨긴다."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )

    # 언어 모델과 임베딩 설정은 모든 기능에서 공유한다.
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6-luna"
    openai_reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh"] = "none"
    openai_max_output_tokens: int = Field(8192, gt=0)
    openai_timeout_seconds: float = Field(60, gt=0)
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = Field(1536, gt=0)

    # 주소를 비워 두면 로컬에서 DB 연결 없이 서버를 시작할 수 있다.
    database_url: SecretStr = SecretStr("")
    neo4j_uri: str = ""
    neo4j_username: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    neo4j_database: str = "neo4j"

    # Spring Boot와 공유하는 내부 인증 정보
    spring_base_url: str = "http://localhost:8080"
    ai_service_token: SecretStr = SecretStr("")

    # Spring과 함께 쓰는 원본 파일 공유 폴더. 비워 두면 자료 처리 요청은 503이다.
    source_storage_root: str = ""

    # 모의 응답은 개발자가 명시적으로 활성화할 때만 사용한다.
    fake_llm: bool = False
    fake_llm_delay_seconds: float = Field(3, ge=0)
