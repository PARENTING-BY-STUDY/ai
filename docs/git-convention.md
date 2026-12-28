# Git 컨벤션과 API별 브랜치

## 1. 커밋 규칙

커밋 첫 줄과 PR 제목은 모두 `타입: 한글 작업 내용` 형식으로 작성한다. 타입 뒤에는 변경한 기능이나 작업 내용만 적는다. `API`라는 단어나 기능 ID·API ID는 넣지 않는다.

| 타입 | 설명 | 예시 |
| --- | --- | --- |
| `feat` | 새 기능 추가 | `feat: 학습 자료 원문 분할 및 임베딩 추가` |
| `fix` | 오류 수정 | `fix: PDF 용량 초과 응답 수정` |
| `docs` | 문서 수정 | `docs: 브랜치와 제목 작성 규칙 정리` |
| `style` | 코드 동작을 유지하는 포맷 수정 | `style: 업로드 컨트롤러 들여쓰기 정리` |
| `refactor` | 기능 동작을 유지하는 코드 구조 개선 | `refactor: 파일 검증 로직 분리` |
| `test` | 테스트 추가 또는 수정 | `test: 지원하지 않는 파일 형식 검증 추가` |
| `build` | 빌드 설정 또는 의존성 변경 | `build: PDF 파서 의존성 추가` |
| `chore` | 기타 유지보수 작업 | `chore: PR 템플릿 추가` |
| `revert` | 이전 변경 되돌리기 | `revert: 업로드 용량 제한 변경 되돌리기` |
| `del` | 기능 또는 파일 삭제 | `del: 사용하지 않는 샘플 PDF 삭제` |

## 2. PR 규칙

### 제목

- 커밋 첫 줄과 같은 형식으로 작성한다. 예시는 `feat: 학습 자료 원문 분할 및 임베딩 추가`와 같다.
- 관련 기능 ID와 API ID는 본문의 `명세` 항목에 적는다. Notion 링크는 넣지 않는다.

### 본문 작성 원칙

- 리뷰어가 1분 안에 변경 내용을 파악할 수 있도록 핵심만 적는다.
- 각 항목은 한 줄로 작성하고 ‘용량 검사 추가’처럼 명사형으로 끝낸다.
- 코드 설명은 생략하고 무엇을 왜 바꿨는지 적는다.
- 해당 사항이 없는 항목은 삭제하지 않고 `없음`으로 표시한다.
- API 구현은 PR 하나에 API 하나를 원칙으로 한다. 여러 API의 중복 로직만 분리하는 경우 [공통 리팩토링](#공통-리팩토링) 기준을 따른다.
- 문서 수정이나 프로젝트 설정 등 API와 무관한 작업은 작업 목적별로 PR을 작성한다.

### 본문 템플릿

```txt
## 작업 내용
- 구현하거나 수정한 내용 (1~3줄)

## 세부 내용
- 명세: 관련 기능 ID, API ID
- 검증: 확인 방법과 결과 (예: 테스트 통과, Postman 200 확인)
- 리뷰 요청: 특히 봐야 할 부분 (없으면 없음)
```

### 작성 예시

```txt
## 작업 내용
- 학습 자료 원문 분할 및 임베딩 추가
- 청크별 원문 위치 저장

## 세부 내용
- 명세: DOC-002, AI-API-001
- 검증: 2쪽 PDF 분할 후 모든 청크의 원문 쪽 번호 일치 확인
- 리뷰 요청: 빈 페이지 이후 쪽 번호 처리
```

### 코드 리뷰

- PR 링크를 디스코드 일일 작업 스레드에 공유하고 메인 리뷰어를 멘션한다.
- 메인 리뷰어는 PR을 리뷰한 뒤 `develop`에 머지한다.
- 메인 리뷰어가 부재하면 작성자는 서브 리뷰어를 멘션한다. 서브 리뷰어가 대신 리뷰하고 머지한다.
- 두 리뷰어가 모두 부재하면 작성자가 직접 머지하고 디스코드에 "부재로 본인 머지"라고 남긴다.
- 오탈자, 일반 문서, 주석 등 간단한 수정은 작성자가 리뷰 없이 바로 머지할 수 있다.

| 작성자 | 메인 리뷰어 | 서브 리뷰어 |
|---|---|---|
| 이규원 | 권이현 | 정다미 |
| 권이현 | 정다미 | 윤지성 |
| 정다미 | 윤지성 | 김석준 |
| 윤지성 | 김석준 | 이규원 |
| 김석준 | 이규원 | 권이현 |

### 머지 규칙

- 변경 사항을 검증할 수 있을 때 PR을 열고, 리뷰에서 요청한 필수 수정 사항을 반영한 뒤 머지한다.
- 충돌이 발생하면 작업자와 형상 관리 담당자가 함께 확인한다.
- 기능 구현을 완료하면 WBS의 작업 상태를 갱신한다.

## 3. 브랜치 규칙

- `main`에는 최종 결과물을 보관한다. 전체 구현을 완료하면 `develop`에서 `main`으로 한 번만 머지한다.
- `develop`은 작업 브랜치를 통합하는 데 사용한다.
- `main`과 `develop`에는 직접 커밋하지 않는다.

### 작업 흐름

- 최신 `develop`에서 작업 브랜치를 만든다.
- PR을 올리기 전 `git pull origin develop`으로 `develop`의 최신 내용을 작업 브랜치에 반영한다.
- 코드 리뷰 규칙에 따라 GitHub PR을 통해 작업 브랜치를 `develop`에 머지한다.

### 브랜치 단위

- API 최초 구현은 명세 1건당 작업 브랜치를 최소 1개 만든다. 서로 다른 API의 기능 변경도 별도 브랜치에서 진행한다.
- 머지한 브랜치는 재사용하지 않는다. 같은 API라도 머지 후 추가 구현, 오류 수정, 리팩토링을 할 때마다 최신 `develop`에서 새 브랜치를 만든다.

#### 공통 리팩토링

- 이미 병합된 여러 API에서 중복 로직을 분리하고 각 API의 동작과 계약을 유지하는 경우에만 하나의 독립된 작업으로 묶을 수 있다.
- 다른 담당자의 영역에 영향을 주면 먼저 해당 담당자와 협의하고 [작업 경계](../AGENTS.md#작업-경계)의 승인 절차를 따른다.
- 최신 `develop`에서 이 작업 전용 `refactor/` 브랜치를 새로 만든다. 기존 기능 브랜치를 재사용하거나 여러 사람의 개별 기능을 한 브랜치에 모으지 않는다.
- 공통화 작업만 하나의 PR로 제출한다. 본문에 영향받는 API ID와 각각의 검증 결과를 적는다. 새 기능이나 동작 변경은 별도 작업으로 분리한다.

### 이름 형식

- 브랜치명은 `타입/도메인-작업내용` 형식으로 작성한다. 영문 소문자를 사용하고 단어는 하이픈(`-`)으로 연결한다.
- 브랜치 타입은 아래 표를 따른다. 새 기능은 브랜치에 `feature`, 커밋에 `feat`를 사용한다.
- 예: `feature/document-upload`, `fix/document-file-size`

| 타입 | 용도 |
| --- | --- |
| `feature` | 새 기능(API) 구현 |
| `fix` | 머지 후 오류 수정 |
| `refactor` | 동작을 유지하는 코드 구조 개선 |
| `docs` | `AGENTS.md`, `README.md`, `docs/` 등 문서만 수정. 에이전트 작업 지침이나 개발 환경 설정 방법을 문서로 정리할 때도 사용 |
| `chore` | 개발 도구나 프로젝트의 실제 설정 변경 등 유지보수 작업 |

머지 후 추가 작업 예시

| 브랜치명 | 설명 |
| --- | --- |
| `fix/document-file-size` | 업로드 용량 검사 오류 수정 (DOC-API-012 머지 후) |
| `fix/auth-login-lock` | 로그인 잠금 시간 오류 수정 (AUTH-API-003 머지 후) |
| `refactor/activity-quiz-validation` | ACT-API-003~005 병합 후 세 답안 처리 방식에 중복된 제출 검증만 분리 |
| `docs/readme` | README 수정 |
| `docs/update-agents-md` | AGENTS.md 작업 지침과 관련 문서 수정 |
| `chore/project-config` | 프로젝트 환경 설정 |

## 4. API별 브랜치명

- 고도화 API에 담당자를 배정하면 해당 담당자 표로 옮기고 `범위`는 `고도화`로 유지한다.
- HTTP 요청 없이 서버 내부에서 처리하는 기능도 API ID별로 브랜치를 분리한다.
- 최초 구현 시 `ACT-API-003`부터 `ACT-API-005`까지처럼 같은 URI를 사용하는 API도 ID가 다르면 브랜치를 분리한다.
- 고도화 작업 브랜치는 담당자가 배정되고 MVP를 완료한 뒤 만든다.

<a id="ai"></a>

### AI 서비스 담당자

| API ID | 기능 | 관련 기능 ID | 범위 | 담당자 |
| --- | --- | --- | --- | --- |
| AI-API-001 | 학습 자료 원문 분할 및 임베딩 | DOC-002 | MVP | 권이현 |
| AI-API-002 | 핵심 개념 및 관계 추출 | DOC-002 | MVP | 김석준 |
| AI-API-003 | 소주제 학습 콘텐츠 생성 | DOC-004 | MVP | 김석준 |
| AI-API-004 | 수확제 콘텐츠 생성 | FES-007 | MVP | 이규원 |
| AI-API-005 | 챗봇 답변·근거 생성 | REL-003 | MVP | 윤지성 |
| AI-API-006 | 자료 처리 완료 콜백 | DOC-002 | MVP | 권이현 |
| AI-API-007 | 주관식 AI 채점 | ACT-005 | MVP | 정다미 |
| AI-API-008 | 주관식 추가 문항 생성 | DOC-004 | 고도화 | 김석준 |
| AI-API-009 | 개념 분석 결과 조회 | DOC-003 | MVP | 권이현 |

`AI-API-006`은 FastAPI가 처리 결과를 전송하고 Spring이 수신한다. 아래 표의 `feature/integration-ai-callback`은 backend의 수신 브랜치다. AI 서버의 전송 작업에는 `feature/document-callback`을 사용한다.

[AI 서버 실행 방법](../README.md)

### 담당자별 목록

#### 윤지성 · 계정·공통, 대화·생존 (15개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| AUTH-API-007 | 인증·인가 공통 처리 | 계정·공통 | MVP | backend | `feature/auth-security` |
| AUTH-API-008 | 입력값 검증 및 표준 오류 응답 | 계정·공통 | MVP | backend | `feature/global-error-response` |
| AUTH-API-001 | 회원가입 | 계정·공통 | MVP | backend | `feature/auth-signup` |
| AUTH-API-003 | 이메일 로그인 | 계정·공통 | MVP | backend | `feature/auth-login` |
| AUTH-API-005 | 로그아웃 | 계정·공통 | MVP | backend | `feature/auth-logout` |
| AUTH-API-006 | 내 진입 상태 조회 | 계정·공통 | MVP | backend | `feature/member-entry` |
| CHR-API-002 | 딸 생성 | 육성·학습 | MVP | backend | `feature/daughter-create` |
| CHR-API-003 | 육성 메인 조회 | 육성·학습 | MVP | backend | `feature/daughter-main` |
| DBG-API-002 | 수치 주입 | 디버그 | MVP | backend | `feature/debug-stat-inject` |
| REL-API-001 | 감정 상태 판정 | 대화·생존 | MVP | backend | `feature/relationship-emotion` |
| REL-API-004 | 가출 판정 | 대화·생존 | MVP | backend | `feature/relationship-runaway-judge` |
| AI-API-005 | 챗봇 답변·근거 생성 | AI 서비스 | MVP | ai | `feature/ai-chat-response` |
| REL-API-002 | 딸 챗봇 질문 | 대화·생존 | MVP | backend | `feature/relationship-chat` |
| REL-API-005 | 복귀 처리 | 대화·생존 | MVP | backend | `feature/relationship-runaway-return` |
| REL-API-006 | 가출 중 다음 달 진행 | 대화·생존 | MVP | backend | `feature/relationship-runaway-month-advance` |

#### 권이현 · 육성·학습(학습 자료), 엔딩 (13개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| DOC-API-001 | 과목 목록 조회 | 육성·학습 | MVP | backend | `feature/document-list` |
| DOC-API-012 | 학습 자료 업로드(과목 추가) | 육성·학습 | MVP | backend | `feature/document-upload` |
| DOC-API-017 | 자료 처리 상태 및 커리큘럼 조회 | 육성·학습 | MVP | backend | `feature/document-status` |
| AI-API-001 | 학습 자료 원문 분할 및 임베딩 | AI 서비스 | MVP | ai | `feature/ai-document-indexing` |
| AI-API-006 | 자료 처리 완료 콜백 | AI 서비스 | MVP | backend | `feature/integration-ai-callback` |
| AI-API-009 | 개념 분석 결과 조회 | AI 서비스 | MVP | ai | `feature/ai-concept-graph` |
| DOC-API-003 | 자료 처리 재시도 | 육성·학습 | MVP | backend | `feature/document-retry` |
| DOC-API-013 | 커리큘럼 구성 및 반영 | 육성·학습 | MVP | backend | `feature/learning-curriculum` |
| END-API-001 | 엔딩 판정 및 잠금 표시 | 엔딩·상점·구독 | MVP | backend | `feature/ending-judge` |
| END-API-002 | 엔딩 결과 조회 | 엔딩·상점·구독 | MVP | backend | `feature/ending-result` |
| FES-API-005 | 워드 퍼즐 결과 제출 | 연간 수확제 | MVP | backend | `feature/festival-word-puzzle-submit` |
| FES-API-016 | 워드 퍼즐 문제 조회 | 연간 수확제 | MVP | backend | `feature/festival-word-puzzle` |
| DBG-API-003 | 가출·엔딩 판정 실행 | 디버그 | MVP | backend | `feature/debug-judgment` |

#### 김석준 · AI 서비스, 육성·학습(정리 노트), 플래시카드 (13개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| AI-API-002 | 핵심 개념 및 관계 추출 | AI 서비스 | MVP | ai | `feature/ai-concept-extraction` |
| AI-API-003 | 소주제 학습 콘텐츠 생성 | AI 서비스 | MVP | ai | `feature/ai-subtopic-content` |
| DOC-API-014 | 소주제 첫 진입 시 노트 장 추가 | 육성·학습 | MVP | backend | `feature/learning-subtopic-entry` |
| DOC-API-015 | 딸의 정리 노트 열람 | 육성·학습 | MVP | backend | `feature/learning-note` |
| DOC-API-004 | AI 생성 실패 폴백 | 육성·학습 | MVP | backend | `feature/document-ai-fallback` |
| ACT-API-001 | 플래시카드 완료(통과·보관) 제출 | 일정·활동 | MVP | backend | `feature/activity-flashcard-submit` |
| ACT-API-014 | 플래시카드 세트 조회 | 일정·활동 | MVP | backend | `feature/activity-flashcard-list` |
| DOC-API-005 | 보관 플래시카드 조회 | 육성·학습 | MVP | backend | `feature/document-flashcard-box` |
| DOC-API-006 | 보관 플래시카드 삭제 | 육성·학습 | MVP | backend | `feature/document-flashcard-box-delete` |
| DOC-API-007 | 보관된 정리 노트 목록 조회 | 육성·학습 | 고도화 | backend | `feature/document-archived-note-list` |
| DOC-API-008 | 보관된 정리 노트 열람 | 육성·학습 | 고도화 | backend | `feature/document-archived-note-detail` |
| DOC-API-009 | 보관된 정리 노트 삭제 | 육성·학습 | 고도화 | backend | `feature/document-archived-note-delete` |
| AI-API-008 | 주관식 추가 문항 생성 | AI 서비스 | 고도화 | ai | `feature/ai-subjective-question` |

#### 정다미 · 일정·활동 (14개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| ACT-API-009 | 휴식 처리 | 일정·활동 | MVP | backend | `feature/activity-rest` |
| SCH-API-001 | 월간 활동 편성 | 일정·활동 | MVP | backend | `feature/schedule-monthly-plan` |
| ACT-API-002 | 채점형 퀴즈 시작 | 일정·활동 | MVP | backend | `feature/activity-quiz-start` |
| ACT-API-003 | 타이머 O/X 답안 처리 | 일정·활동 | MVP | backend | `feature/activity-quiz-ox-answer` |
| ACT-API-004 | 4지선다 답안 처리 | 일정·활동 | MVP | backend | `feature/activity-quiz-choice-answer` |
| ACT-API-011 | 진행 중 행동칸 조회(이어 풀기) | 일정·활동 | MVP | backend | `feature/activity-slot-detail` |
| ACT-API-005 | 주관식 답안 처리 | 일정·활동 | MVP | backend | `feature/activity-quiz-essay-answer` |
| ACT-API-006 | 만점 보너스 지급 | 일정·활동 | MVP | backend | `feature/activity-quiz-perfect-bonus` |
| ACT-API-007 | 퀴즈 종료 및 기본 성장 반영 | 일정·활동 | MVP | backend | `feature/activity-quiz-finish` |
| ACT-API-008 | 아르바이트 재화 반영 | 일정·활동 | MVP | backend | `feature/activity-part-time-reward` |
| AI-API-007 | 주관식 AI 채점 | AI 서비스 | MVP | ai | `feature/ai-subjective-grading` |
| DBG-API-001 | 연차·월 이동 | 디버그 | MVP | backend | `feature/debug-time-jump` |
| SCH-API-002 | 월간 진행 전환 | 일정·활동 | MVP | backend | `feature/schedule-month-transition` |
| SCH-API-003 | 연차 진행 전환 | 일정·활동 | MVP | backend | `feature/schedule-year-transition` |

#### 이규원 · 연간 수확제 (15개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| FES-API-001 | 연간 수확제 종목 선택 | 연간 수확제 | MVP | backend | `feature/festival-event-select` |
| FES-API-008 | 토너먼트 대진 조회 | 연간 수확제 | MVP | backend | `feature/festival-bracket` |
| FES-API-009 | 대진 및 상대 생성 | 연간 수확제 | MVP | backend | `feature/festival-bracket-generate` |
| FES-API-012 | 수확제 종목 조회 | 연간 수확제 | MVP | backend | `feature/festival-event-list` |
| FES-API-002 | 스피드 빙고 선택 결과 제출 | 연간 수확제 | MVP | backend | `feature/festival-speed-bingo-submit` |
| FES-API-003 | 핀포인트 답 제출 | 연간 수확제 | MVP | backend | `feature/festival-pinpoint-submit` |
| FES-API-007 | 수확제 건너뛰기 | 연간 수확제 | MVP | backend | `feature/festival-skip` |
| FES-API-013 | 스피드 빙고 콘텐츠 조회 | 연간 수확제 | MVP | backend | `feature/festival-speed-bingo` |
| FES-API-014 | 핀포인트 문제 조회 | 연간 수확제 | MVP | backend | `feature/festival-pinpoint` |
| AI-API-004 | 수확제 콘텐츠 생성 | AI 서비스 | MVP | ai | `feature/ai-festival-content` |
| FES-API-004 | 스피드벨 타격 제출 | 연간 수확제 | MVP | backend | `feature/festival-speed-bell-strike` |
| FES-API-006 | 수확제 등급 및 보상 반영 | 연간 수확제 | MVP | backend | `feature/festival-result-reward` |
| FES-API-010 | 수확제 문제 다시 만들기 | 연간 수확제 | MVP | backend | `feature/festival-content-retry` |
| FES-API-015 | 스피드벨 카드 조회 | 연간 수확제 | MVP | backend | `feature/festival-speed-bell` |
| DBG-API-004 | 수확제 부문 실행 | 디버그 | MVP | backend | `feature/debug-festival-run` |

#### 고도화, MVP 완료 후 (36개)

| API ID | 기능 | 파트 | 범위 | 저장소 | 브랜치명 |
| --- | --- | --- | --- | --- | --- |
| AUTH-API-002 | 추천 닉네임 조회 | 계정·공통 | 고도화 | backend | `feature/auth-nickname-suggestion` |
| AUTH-API-004 | 소셜 로그인 | 계정·공통 | 고도화 | backend | `feature/auth-social-login` |
| AUTH-API-009 | 회원 정보 조회 | 계정·공통 | 고도화 | backend | `feature/member-info` |
| AUTH-API-010 | 회원 탈퇴 | 계정·공통 | 고도화 | backend | `feature/member-withdrawal` |
| AUTH-API-011 | 비밀번호 재설정 요청 | 계정·공통 | 고도화 | backend | `feature/auth-password-reset-request` |
| AUTH-API-012 | 비밀번호 재설정 | 계정·공통 | 고도화 | backend | `feature/auth-password-reset` |
| AUTH-API-013 | 닉네임 변경권 사용 | 계정·공통 | 고도화 | backend | `feature/member-nickname-change` |
| AUTH-API-014 | 소셜 가입 완료 | 계정·공통 | 고도화 | backend | `feature/auth-social-signup-complete` |
| AUTH-API-015 | 회원 탈퇴 철회 | 계정·공통 | 고도화 | backend | `feature/member-withdrawal-cancel` |
| CHR-API-001 | 딸 초기화 | 육성·학습 | 고도화 | backend | `feature/daughter-reset` |
| DOC-API-002 | 과목 삭제 | 육성·학습 | 고도화 | backend | `feature/document-delete` |
| DOC-API-010 | 고정 주제 프리셋 목록 조회 | 육성·학습 | 고도화 | backend | `feature/document-preset-list` |
| DOC-API-011 | 고정 주제 프리셋 선택 | 육성·학습 | 고도화 | backend | `feature/document-preset-select` |
| DOC-API-016 | 퀴즈 힌트 사용 | 육성·학습 | 고도화 | backend | `feature/activity-quiz-hint` |
| ACT-API-010 | 간식 주기 | 일정·활동 | 고도화 | backend | `feature/activity-snack` |
| ACT-API-012 | 스트레스 방어권 켜기·끄기 | 일정·활동 | 고도화 | backend | `feature/activity-stress-shield` |
| ACT-API-013 | 인벤토리 조회 | 일정·활동 | 고도화 | backend | `feature/activity-inventory` |
| SCH-API-004 | 다음 소주제로 넘기기 | 일정·활동 | 고도화 | backend | `feature/schedule-subtopic-advance` |
| SCH-API-005 | 소주제 넘김 설정 | 일정·활동 | 고도화 | backend | `feature/schedule-subtopic-advance-setting` |
| REL-API-003 | 미접속 호감도 반영 | 대화·생존 | 고도화 | backend | `feature/relationship-absence-affection` |
| FES-API-011 | 수확제 경기 기권 | 연간 수확제 | 고도화 | backend | `feature/festival-forfeit` |
| END-API-003 | 엔딩 후 과목 자료 처리 | 엔딩·상점·구독 | 고도화 | backend | `feature/ending-document-cleanup` |
| SHP-API-001 | 상점 목록 조회 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-product-list` |
| SHP-API-002 | 인게임 상품 구매 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-purchase` |
| SHP-API-003 | 보따리 확률 조회 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-bundle-odds` |
| SHP-API-004 | 보따리 구매·개봉 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-bundle-purchase` |
| SHP-API-005 | 아이템 사용 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-item-use` |
| SHP-API-006 | 방 조회 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-room` |
| SHP-API-007 | 가구 배치 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-room-furniture` |
| SHP-API-008 | 옷장 조회 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-wardrobe` |
| SHP-API-009 | 외형 적용 | 엔딩·상점·구독 | 고도화 | backend | `feature/shop-appearance-apply` |
| RNK-API-001 | 그룹 랭킹 조회 | 엔딩·상점·구독 | 고도화 | backend | `feature/ranking-group` |
| RNK-API-002 | 티어·그룹 편성 및 월간 초기화 | 엔딩·상점·구독 | 고도화 | backend | `feature/ranking-monthly-reset` |
| SUB-API-001 | 월간 구독 혜택 적용 | 엔딩·상점·구독 | 고도화 | backend | `feature/subscription-benefit` |
| SUB-API-002 | 구독 만료 시 유지 과목 선택 | 엔딩·상점·구독 | 고도화 | backend | `feature/subscription-active-document` |
| SUB-API-003 | 구독 신청(모의 결제) | 엔딩·상점·구독 | 고도화 | backend | `feature/subscription-apply` |
