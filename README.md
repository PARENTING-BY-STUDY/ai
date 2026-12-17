# 어쩌다 보니 공부로 육아 중 · AI 서버

학습 자료 분석, 퀴즈 생성, 채점, 챗봇을 담당하는 FastAPI 서버입니다.
현재는 `GET /health`로 서버 상태를 확인할 수 있으며, 기능별 API는 개발 예정입니다.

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

[API 명세서](https://app.notion.com/p/4390e566362580d4b207f3f7d52e035c) · [로컬 API 문서](http://127.0.0.1:8000/docs) · [개발 규칙](AGENTS.md)
