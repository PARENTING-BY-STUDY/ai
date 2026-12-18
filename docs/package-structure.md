# 프로젝트 패키지 구조 및 파일 관리 규칙

## 1. 요청 처리 흐름

`app/main.py`에서 FastAPI 앱을 구성한다. 기능 라우터는 입력을 검증하고 서비스를 호출한다. 서비스는 필요한 파이프라인과 저장소를 조합하고 최종 응답을 구성한다. 아래 표는 구현할 코드의 위치를 나타내며 빈 패키지도 포함한다.

| 위치 | 책임 |
| --- | --- |
| `app/api/health.py` | 상태 확인 |
| `app/api/v1/router.py` | 기능 라우터 등록과 공통 서비스 인증 |
| `app/api/v1/{기능}.py` | 기능별 라우터. 입력 검증 후 서비스 호출 |
| `app/api/deps.py` | 요청에 필요한 인증, 연결, 모델 클라이언트 의존성 |
| `app/schemas/` | 요청·응답 모델과 공통 `CamelModel` |
| `app/services/` | 기능별 실행 순서, 상태 및 재시도 관리 |
| `app/pipelines/`, `app/pipelines/chains/` | 여러 AI 처리 단계와 LangChain 체인 구성 |
| `app/workers/` | 백그라운드 작업 실행과 서비스 호출 |

## 2. 기능별 진입점

| API ID | 파일 | 역할 |
| --- | --- | --- |
| AI-API-001 | `app/api/v1/document.py` | 원문 분할과 임베딩 |
| AI-API-002 | `app/api/v1/concept.py` | 개념 및 관계 추출 |
| AI-API-003 | `app/api/v1/learning.py` | 소주제 콘텐츠 생성 |
| AI-API-004 | `app/api/v1/festival.py` | 수확제 콘텐츠 생성 |
| AI-API-005 | `app/api/v1/chat.py` | 챗봇 답변과 근거 생성 |
| AI-API-006 | `app/clients/spring_client.py` | Spring에 보내는 완료 콜백 |
| AI-API-007 | `app/api/v1/grading.py` | 주관식 채점 |

미배정 고도화 기능은 [AI 담당표](git-convention.md#ai)를 확인한 뒤 별도 요청이 있을 때만 추가한다.

## 3. 자료 처리와 공통 모듈

| 위치 | 책임 |
| --- | --- |
| `app/loaders/`, `app/chunking/` | 파일에서 텍스트 추출, 원문 위치를 유지하며 분할 |
| `app/embeddings/`, `app/retrieval/` | 임베딩 처리와 허용 범위 내 검색 |
| `app/ontology/` | 개념과 관계의 의미 및 그래프 처리 |
| `app/prompts/` | 기능별 지시문 |
| `app/data/world/`, `app/data/characters/` | 세계관과 등장인물 설정 |
| `app/validators/` | 생성 결과의 구조, 정답과 근거 검증 |
| `app/core/` | 설정, 로깅, 예외, 인증 및 자원 수명 관리 |
| `app/clients/` | LLM, 임베딩, Spring 등 외부 통신 |
| `app/db/`, `app/repositories/` | DB 연결 구성과 저장·조회 쿼리 |

## 4. Backend 패키지와의 대응

Backend 문서를 함께 볼 때 아래 대응 관계를 참고한다. AI 서버에는 Backend의 도메인별 패키지 구조를 그대로 옮기지 않는다.

| Backend | AI | 역할 |
| --- | --- | --- |
| `controller/` | `app/api/v1/` | 요청 수신과 응답 |
| `service/` | `app/services/` | 업무 처리와 실행 순서 관리 |
| `dto/` | `app/schemas/` | 요청·응답 데이터 구조 |
| `repository/` | `app/repositories/` | DB 조회와 저장 |
| `global/config/`, `global/security/`, `global/error/` | `app/core/` | 설정, 인증, 예외 등 공통 기능 |
| `integration/ai/client/` | `app/clients/` | 상대 서버와 외부 서비스 통신 |
| 해당 없음 | `app/pipelines/`, `app/chunking/`, `app/embeddings/`, `app/retrieval/`, `app/ontology/`, `app/validators/`, `app/workers/` | AI 처리 단계, 검색, 검증, 백그라운드 작업 |

## 5. 테스트와 파일 관리

- 함수·모델·클라이언트 단위 검증은 `tests/unit/`, 라우팅과 구성 요소 간 연동은 `tests/integration/`, 생성 결과의 품질 평가는 `tests/evaluation/`에 둔다. 공통 픽스처는 `tests/conftest.py`에서 재사용한다.
- 테스트 파일은 `test_{대상}.py`, 테스트 함수는 `test_{검증 내용}()` 형식으로 작성한다.
- 비슷한 기능과 기존 인터페이스를 먼저 확인한다. 요청과 관계없는 모듈 이동, 빈 클래스 생성, 일괄 포맷 변경은 피한다.
- 공통 모듈이나 담당 경계를 변경할 때는 [작업 경계](../AGENTS.md#작업-경계)를 따른다. 구조가 바뀌면 이 표와 관련 문서를 함께 갱신한다.
