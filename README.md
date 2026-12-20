# 어쩌다 보니 공부로 육아 중 · AI 서버

학습 자료 분석, 퀴즈 생성, 채점, 챗봇을 담당하는 FastAPI 서버입니다.
현재는 `GET /health`로 서버 상태를 확인할 수 있으며, 기능별 API는 개발 예정입니다.

> **AI 에이전트 필독** · 작업을 시작하기 전에 [git-convention.md](docs/git-convention.md)를 포함해 `docs/`와 모든 하위 폴더의 `.md` 파일을 모두 읽어 주세요.

## 로컬 실행

Python 3.14 이상과 uv를 준비한 뒤 `ai/` 폴더에서 PowerShell로 실행합니다.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked
uv run fastapi dev
```

[서버 상태](http://127.0.0.1:8000/health)에 `{"status":"ok"}`가 표시되면 실행 성공입니다.
기본 설정으로는 DB나 OpenAI 키 없이도 상태를 확인할 수 있습니다.

## 환경 설정

- **OpenAI** · `OPENAI_API_KEY`는 Windows 사용자 환경 변수에 등록하고 터미널을 다시 엽니다.
- **모의 응답** · `.env`에서 `FAKE_LLM=true`로 설정하면 고정 응답을 사용하고 임베딩 호출은 차단합니다.
- **DB와 Spring** · [.env.example](.env.example)을 참고해 `.env`를 설정합니다. `AI_SERVICE_TOKEN`은 Spring과 같은 값을 사용합니다.
- **원본 파일 공유 폴더** · `SOURCE_STORAGE_ROOT`에 Spring이 원본 파일을 저장하는 폴더 경로를 설정합니다. 비워 두면 자료 처리 요청(AI-API-001)은 503으로 응답합니다.

## 테스트

```powershell
uv run --locked pytest
```

## 담당 기능

| 담당 | 기능 |
|---|---|
| A | 챗봇 답변 및 근거 생성 |
| B | 원문 분할, 임베딩, Spring 완료 알림 |
| C | 개념과 관계 추출, 소주제 학습 콘텐츠 생성 |
| D | 주관식 채점 |
| E | 수확제 콘텐츠 생성 |

## 브랜치 규칙

[PR 양식 · 커밋 규칙 · 전체 API별 브랜치](docs/git-convention.md)

- **API 명세 1개당 작업 브랜치를 최소 1개 생성합니다.** 서로 다른 API는 각각 별도 브랜치에서 작업합니다.
- 모든 작업 브랜치는 최신 `develop`에서 생성합니다. 개발 기간에는 GitHub PR을 통해 `develop`에만 병합합니다.
- **전체 기능 구현과 통합 테스트를 완료한 뒤 `develop`에서 `main`으로 PR을 열어 최종 1회만 병합합니다.**
- `main`과 `develop`에는 직접 커밋하거나 푸시하지 않습니다.
- **병합한 브랜치는 재사용하지 않습니다.** 같은 API라도 병합 후 추가 구현, 오류 수정, 리팩토링 등 후속 작업을 할 때마다 최신 `develop`에서 새 이름으로 브랜치를 만듭니다.
- 브랜치명은 `타입/도메인-작업내용` 형식으로 작성하고 영문 소문자와 하이픈을 사용합니다.

### 브랜치명 예시

| 브랜치명 | 설명 |
| --- | --- |
| `main` | 프로젝트 최종 결과물 (1회 병합) |
| `develop` | 개발 기간 중 기능 통합과 검증 |
| `feature/ai-document-indexing` | AI-API-001 원문 분할 및 임베딩 |
| `feature/ai-concept-extraction` | AI-API-002 개념 및 관계 추출 |
| `feature/ai-subtopic-content` | AI-API-003 학습 콘텐츠 생성 |
| `feature/ai-festival-content` | AI-API-004 수확제 콘텐츠 생성 |
| `feature/ai-chat-response` | AI-API-005 챗봇 답변 생성 |
| `feature/document-callback` | AI-API-006 자료 처리 완료 알림 전송 |
| `feature/ai-subjective-grading` | AI-API-007 주관식 채점 |
| `fix/document-page-number` | 병합 후 원문 페이지 번호 오류 수정 |
| `refactor/document-indexing` | 병합 후 원문 분할 코드 리팩토링 |
| `docs/readme` | README 작성 및 수정 |
| `chore/project-config` | 프로젝트 환경 설정 |

[로컬 API 문서](http://127.0.0.1:8000/docs) · [개발 규칙](AGENTS.md)
