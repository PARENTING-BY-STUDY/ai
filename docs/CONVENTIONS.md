# AI 프로젝트 협업 컨벤션과 API별 브랜치

[Ground Rule · 4. 컨벤션](https://app.notion.com/p/bef0e566362582de889a81c5186941e9) · [전체 API 명세서](https://app.notion.com/p/4390e566362580e1afa4ecbdaa03e19b) · [AI 서버 실행 방법](../README.md)

**API 명세 1건당 작업 브랜치를 최소 1개 만든다. 병합 후에는 같은 API라도 새 브랜치를 만든다.**

[PR 작성](#pr) · [커밋](#commit) · [리뷰와 병합](#review) · [브랜치 운영](#branch) · [AI 서비스 8건](#ai) · [전체 목록](#catalog)

<a id="pr"></a>
## 1. PR 작성

**제목**은 커밋 첫 줄과 같은 `타입: 한글 작업 내용` 형식으로 쓴다. 타입 뒤에는 변경한 기능이나 작업 내용만 적고, `API`라는 단어나 기능 ID·API ID는 넣지 않는다.

**본문**은 변경 결과와 검증 방법·결과를 각각 한 줄로 요약한다. 관련 기능 ID와 API ID는 `명세` 항목에 명세 링크와 함께 적는다. 리뷰어에게 요청할 내용이 없으면 마지막 줄을 지운다. 파일별 변경 목록이나 커밋 로그는 반복하지 않는다.

### 복사용 양식

```markdown
## 작업 내용
- [무엇을 구현하거나 수정했는지]

## 세부 내용
- 명세: [기능 ID · API ID](Notion 명세 링크)
- 검증: [실행한 테스트 또는 확인 방법] → [결과]
- 리뷰 요청: [확인이 필요한 사항만]
```

### 작성 예시

제목 · `feat: 학습 자료 원문 분할 및 임베딩 추가`

**작업 내용**
- PDF를 페이지별로 분할하고 각 청크의 원문 위치와 임베딩을 저장했습니다.

**세부 내용**
- 명세: [DOC-002 · AI-API-001](https://app.notion.com/p/cce0e566362583cc9e0881dec7b16bc6)
- 검증: 2쪽 PDF로 저장 결과 확인 → 모든 청크의 쪽 번호가 원문과 일치했습니다.
- 리뷰 요청: 빈 페이지를 건너뛸 때 원문 쪽 번호가 유지되는지 확인해 주세요.

위 검증 문구는 작성 예시다. 실제 PR에는 직접 확인한 결과를 쓰고 실행하지 못한 검증은 사유를 적는다.

<a id="commit"></a>
## 2. 커밋

커밋 첫 줄은 `타입: 한글 작업 내용` 형식으로 쓴다. PR 제목과 마찬가지로 `API`라는 단어나 기능 ID·API ID는 넣지 않는다. 새 기능의 브랜치 접두어는 `feature/`, 커밋 타입은 `feat`를 쓴다.

| 타입 | 용도 | 예시 |
| --- | --- | --- |
| `feat` | 새 기능 | `feat: 주관식 채점 추가` |
| `fix` | 오류 수정 | `fix: 빈 페이지 이후 쪽 번호 오류 수정` |
| `docs` | 문서 변경 | `docs: 임베딩 설정 안내 갱신` |
| `style` | 동작 변화 없는 서식 수정 | `style: 채점 라우터 들여쓰기 정리` |
| `refactor` | 동작을 유지하는 구조 개선 | `refactor: 원문 분할 로직 분리` |
| `test` | 테스트 추가·수정 | `test: 허용 범위 밖 자료 검색 차단 검증` |
| `build` | 빌드·의존성 변경 | `build: PDF 파서 의존성 추가` |
| `chore` | 기타 유지보수 | `chore: PR 양식 추가` |
| `revert` | 이전 변경 되돌리기 | `revert: 청크 크기 변경 되돌리기` |
| `del` | 기능·파일 삭제 | `del: 미사용 샘플 문서 삭제` |

<a id="review"></a>
## 3. 리뷰와 병합

1. 변경 사항을 검증할 수 있을 때 `develop`을 대상으로 PR을 연다.
2. 디스코드 일일 작업 스레드에 PR 링크를 공유하고 리뷰어를 멘션한다. API 계약이나 DB 스키마가 바뀌면 영향을 받는 영역의 담당자에게도 리뷰를 요청한다.
3. 필수 수정 의견을 반영하고 다시 검증한다. 충돌은 작업자와 형상관리 담당자가 함께 확인한다.
4. 개발 기간에는 모든 작업 브랜치를 PR을 통해 `develop`에만 병합한다. 기능 완료 시 WBS 상태를 갱신한다.
5. **전체 기능 구현과 통합 테스트를 완료한 뒤 `develop`에서 `main`으로 PR을 열어 최종 1회만 병합한다.**

### 리뷰어 배정안

Ground Rule에서 리뷰어 배정과 브랜치 운영은 팀 합의 전 검토안이다. 아래 배정은 A~E 표기로 옮겼으며, 브랜치 작업에는 현재 저장소의 규칙을 적용한다.

| 작성자 | 리뷰어 |
| --- | --- |
| A | C, E |
| B | D, A |
| C | E, B |
| D | A, C |
| E | B, D |

<a id="branch"></a>
## 4. 브랜치 운영

- `develop`은 개발과 기능 통합에 사용하고 `main`은 프로젝트 최종 결과물만 보관한다.
- `main`과 `develop`에는 직접 커밋하거나 푸시하지 않는다.
- 모든 작업 브랜치는 최신 `develop`에서 `타입/도메인-작업내용` 형식으로 만든다. 영문 소문자를 쓰고 단어는 하이픈으로 잇는다.
- 서로 다른 API를 한 브랜치에 섞지 않는다. 같은 기능 ID를 공유해도 API ID가 다르면 분리한다. 조회와 제출 명세가 따로 있으면 각각 작업한다.
- 병합된 브랜치는 재사용하지 않는다. 후속 작업마다 최신 `develop`에서 새 이름을 정한다.

| 작업 | 브랜치 예시 |
| --- | --- |
| 최초 구현 | `feature/document-indexing` |
| 병합 후 기능 추가 | `feature/document-markdown-support` |
| 병합 후 오류 수정 | `fix/document-page-number` |
| 병합 후 구조 개선 | `refactor/document-indexing` |
| 문서 수정 | `docs/readme` |
| 프로젝트 설정 | `chore/project-config` |

<a id="catalog"></a>
## 5. API별 최초 작업 브랜치

2026-12-17 기준 총 **105건**이다. AI 서비스 8건을 먼저 정리했다. 그 외 97건은 다른 영역과 협업할 때 참고하고 해당 구현 저장소에서 사용한다. 각 API ID를 누르면 Notion 원문이 열린다.

**내부 처리** 표시는 HTTP 경로가 없는 SYSTEM 명세 18건이다. 이 항목에도 별도 작업 브랜치를 배정했다. 브랜치명은 기존 저장소 예시와 팀 규칙을 바탕으로 정한 제안이며 실제 생성 여부와는 별개다.

[AI](#ai) · [AUTH](#auth) · [GAM](#gam) · [CHR](#chr) · [DOC](#doc) · [SCH](#sch) · [ACT](#act) · [REL](#rel) · [FES](#fes) · [END](#end) · [SHP](#shp) · [SUB](#sub) · [RNK](#rnk) · [DBG](#dbg)

<a id="ai"></a>
### AI 서비스 · 8건

AI-API-006은 FastAPI가 Spring에 보내는 완료 알림이다. AI-API-008은 담당 미배정으로 브랜치명만 제안한다.

| API ID | 기능 | 관련 기능 ID | 담당 | 브랜치명 |
| --- | --- | --- | --- | --- |
| [AI-API-001](https://app.notion.com/p/cce0e566362583cc9e0881dec7b16bc6) | 학습 자료 원문 분할 및 임베딩 | DOC-002 | B | `feature/document-indexing` |
| [AI-API-002](https://app.notion.com/p/57c0e5663625834b99d981e35c7ae21f) | 핵심 개념 및 관계 추출 | DOC-002 | C | `feature/concept-extraction` |
| [AI-API-003](https://app.notion.com/p/a970e566362583a3aca3815501d640d2) | 소주제 학습 콘텐츠 생성 | DOC-004 | C | `feature/learning-content` |
| [AI-API-004](https://app.notion.com/p/e4e0e566362583c6a274019db1bd5ab2) | 수확제 콘텐츠 생성 | FES-007 | E | `feature/festival-content` |
| [AI-API-005](https://app.notion.com/p/6ff0e566362582b2bd668139547199d6) | 챗봇 답변·근거 생성 | REL-003 | A | `feature/chat-response` |
| [AI-API-006](https://app.notion.com/p/5a50e5663625827bbc7b011d8d3db840) | 자료 처리 완료 콜백 | DOC-002 | B | `feature/document-callback` |
| [AI-API-007](https://app.notion.com/p/8b50e56636258254aa0a0136b1b7489d) | 주관식 AI 채점 | ACT-005 | D | `feature/subjective-grading` |
| [AI-API-008](https://app.notion.com/p/bca0e566362582cc96ba819afa32f12c) | 주관식 추가 문항 생성 | DOC-004 | 미정 | `feature/subjective-question-generation` |

<a id="auth"></a>
### 인증·계정 · 15건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [AUTH-API-001](https://app.notion.com/p/3270e5663625824aa5a101d30294c524) | 회원가입 | AUTH-002 | `feature/auth-signup` |
| [AUTH-API-002](https://app.notion.com/p/bb70e5663625833aa9e301323aed0ac8) | 추천 닉네임 조회 | AUTH-002 | `feature/auth-nickname-suggestions` |
| [AUTH-API-003](https://app.notion.com/p/4fd0e56636258369a71081c975630a85) | 이메일 로그인 | AUTH-001, AUTH-007 | `feature/auth-login` |
| [AUTH-API-004](https://app.notion.com/p/3c90e5663625832dbb198118ff1a6c6f) | 소셜 로그인 | AUTH-001, AUTH-007 | `feature/auth-social-login` |
| [AUTH-API-005](https://app.notion.com/p/4410e5663625825baa3381e7b4ab1fe0) | 로그아웃 | AUTH-004 | `feature/auth-logout` |
| [AUTH-API-006](https://app.notion.com/p/9d10e56636258363873d81f15bc75db4) | 내 진입 상태 조회 | AUTH-003, CHR-005 | `feature/auth-entry-status` |
| [AUTH-API-007](https://app.notion.com/p/1610e5663625824f8aff016454dcd7f8) | 인증·인가 공통 처리 · 내부 처리 | AUTH-007 | `feature/auth-access-control` |
| [AUTH-API-008](https://app.notion.com/p/8f60e56636258331a50f8169e0d3d6ac) | 입력값 검증 및 표준 오류 응답 · 내부 처리 | AUTH-008 | `feature/auth-input-validation` |
| [AUTH-API-009](https://app.notion.com/p/5d70e566362583f7bf7301924974a8e7) | 회원 정보 조회 | AUTH-005 | `feature/account-profile` |
| [AUTH-API-010](https://app.notion.com/p/37d0e566362583a0b41181f6d37ad7b7) | 회원 탈퇴 | AUTH-005 | `feature/account-withdraw` |
| [AUTH-API-011](https://app.notion.com/p/7e80e5663625836e906d014d16b41bbe) | 비밀번호 재설정 요청 | AUTH-006 | `feature/auth-password-reset-request` |
| [AUTH-API-012](https://app.notion.com/p/82a0e56636258222894f01f96e023110) | 비밀번호 재설정 | AUTH-006 | `feature/auth-password-reset` |
| [AUTH-API-013](https://app.notion.com/p/a400e5663625824da657812de99edea2) | 닉네임 변경권 사용 | AUTH-009, SHP-006 | `feature/account-nickname-change` |
| [AUTH-API-014](https://app.notion.com/p/5110e56636258263ae14019d50a8bc40) | 소셜 가입 완료 | AUTH-001, AUTH-002, AUTH-007 | `feature/auth-social-signup` |
| [AUTH-API-015](https://app.notion.com/p/bf60e566362583338767815c5aded423) | 회원 탈퇴 철회 | AUTH-005 | `feature/account-withdraw-cancel` |

<a id="gam"></a>
### 육성·학습 · 8건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [GAM-001](https://app.notion.com/p/16c0e566362583acaa0b814329fc5b5e) | 딸 생성 | CHR-001, CHR-005 | `feature/daughter-create` |
| [GAM-002](https://app.notion.com/p/c1e0e566362583a2bcab014bfd8a38d8) | 육성 메인 조회 | CHR-002, CHR-003 | `feature/game-main` |
| [GAM-003](https://app.notion.com/p/4c00e5663625825fbd6d81164865108c) | 학습 자료 업로드(과목 추가) | DOC-001 | `feature/document-upload` |
| [GAM-004](https://app.notion.com/p/4cd0e5663625824b9a858122d41d1ad7) | 커리큘럼 구성 및 반영 · 내부 처리 | DOC-003 | `feature/learning-curriculum` |
| [GAM-005](https://app.notion.com/p/4d60e56636258327b519011a05e7a503) | 소주제 첫 진입 시 노트 장 추가 | DOC-005 | `feature/note-chapter-unlock` |
| [GAM-006](https://app.notion.com/p/2ba0e56636258263935101346993fccf) | 딸의 정리 노트 열람 | DOC-006, DOC-011 | `feature/note-view` |
| [GAM-007](https://app.notion.com/p/7100e56636258366bdbc01a6d01fcf4e) | 퀴즈 힌트 사용 | DOC-007, ACT-006 | `feature/quiz-hint` |
| [GAM-008](https://app.notion.com/p/9350e566362582c79668014351545b1a) | 자료 처리 상태 및 커리큘럼 조회 | DOC-001, DOC-003 | `feature/document-status` |

<a id="chr"></a>
### 딸 초기화 · 1건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [CHR-API-001](https://app.notion.com/p/1fd0e5663625820da5d381316e3a43ae) | 딸 초기화 | CHR-004 | `feature/daughter-reset` |

<a id="doc"></a>
### 과목·자료·보관 · 11건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [DOC-API-001](https://app.notion.com/p/5210e56636258365a96c815786c45514) | 과목 목록 조회 | DOC-008 | `feature/document-subject-list` |
| [DOC-API-002](https://app.notion.com/p/c7d0e566362582b6af7b81a5c39ddef8) | 과목 삭제 | DOC-008 | `feature/document-subject-delete` |
| [DOC-API-003](https://app.notion.com/p/15d0e566362582e382f1819b5c3978e4) | 자료 처리 재시도 | DOC-009, DOC-002 | `feature/document-retry` |
| [DOC-API-004](https://app.notion.com/p/e5d0e566362583e49115814a0f073bb0) | AI 생성 실패 폴백 · 내부 처리 | DOC-009 | `feature/document-ai-fallback` |
| [DOC-API-005](https://app.notion.com/p/7200e566362582db859c01a87bfdabc1) | 보관 플래시카드 조회 | DOC-012 | `feature/archive-flashcard-list` |
| [DOC-API-006](https://app.notion.com/p/f670e566362583dcacbb019d689b817e) | 보관 플래시카드 삭제 | DOC-012 | `feature/archive-flashcard-delete` |
| [DOC-API-007](https://app.notion.com/p/3b00e56636258298a752016d7824e1d5) | 보관된 정리 노트 목록 조회 | DOC-013 | `feature/archive-note-list` |
| [DOC-API-008](https://app.notion.com/p/5f00e566362582d5b6f101d24438f580) | 보관된 정리 노트 열람 | DOC-013 | `feature/archive-note-detail` |
| [DOC-API-009](https://app.notion.com/p/b400e5663625822bb78d01e19861c1b1) | 보관된 정리 노트 삭제 | DOC-013, DOC-008 | `feature/archive-note-delete` |
| [DOC-API-010](https://app.notion.com/p/5b10e566362583f7aa97018631d33c0b) | 고정 주제 프리셋 목록 조회 | DOC-010 | `feature/document-preset-list` |
| [DOC-API-011](https://app.notion.com/p/6030e566362582dc8114018edf42f883) | 고정 주제 프리셋 선택 | DOC-010 | `feature/document-preset-select` |

<a id="sch"></a>
### 일정 · 5건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [SCH-API-001](https://app.notion.com/p/8840e566362583878abc814d6718c664) | 월간 활동 편성 | SCH-001 | `feature/schedule-plan` |
| [SCH-API-002](https://app.notion.com/p/6440e5663625836e824c81a3cffe0333) | 월간 진행 전환 · 내부 처리 | SCH-002 | `feature/schedule-next-month` |
| [SCH-API-003](https://app.notion.com/p/9b00e5663625832bb7260165756e7625) | 연차 진행 전환 · 내부 처리 | SCH-003 | `feature/schedule-next-year` |
| [SCH-API-004](https://app.notion.com/p/61f0e5663625827d9127016fa4a2ebee) | 다음 소주제로 넘기기 | SCH-004 | `feature/schedule-subtopic-skip` |
| [SCH-API-005](https://app.notion.com/p/c8e0e566362583a7bbf901bd0842ec74) | 소주제 넘김 설정 | SCH-004, SCH-002 | `feature/schedule-skip-settings` |

<a id="act"></a>
### 활동·퀴즈 · 14건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [ACT-API-001](https://app.notion.com/p/6630e566362582bba51601a2cacc6b96) | 플래시카드 완료(통과·보관) 제출 | ACT-001, DOC-012 | `feature/activity-flashcard-submit` |
| [ACT-API-001-GET](https://app.notion.com/p/40c0e5663625833181e501bf8ed50f6c) | 플래시카드 세트 조회 | ACT-001 | `feature/activity-flashcard-list` |
| [ACT-API-002](https://app.notion.com/p/3a40e56636258369bcc281ec921adba5) | 채점형 퀴즈 시작 | ACT-002, ACT-011 | `feature/activity-quiz` |
| [ACT-API-003](https://app.notion.com/p/b440e5663625824d836181c9bf500e40) | 타이머 O/X 답안 처리 | ACT-003, ACT-012 | `feature/activity-ox-submit` |
| [ACT-API-004](https://app.notion.com/p/7360e5663625832c89868158b12687dd) | 4지선다 답안 처리 | ACT-004, ACT-012 | `feature/activity-choice-submit` |
| [ACT-API-005](https://app.notion.com/p/5f50e566362582309d9881a31b180b6e) | 주관식 답안 처리 | ACT-005, ACT-012 | `feature/activity-subjective-submit` |
| [ACT-API-006](https://app.notion.com/p/0ad0e5663625821389c6810cdb8eeb55) | 만점 보너스 지급 · 내부 처리 | ACT-006 | `feature/activity-perfect-bonus` |
| [ACT-API-007](https://app.notion.com/p/cf40e5663625826cb61a01f6edfcd85e) | 퀴즈 종료 및 기본 성장 반영 · 내부 처리 | ACT-007, ACT-011 | `feature/activity-quiz-finish` |
| [ACT-API-008](https://app.notion.com/p/d0a0e566362582e59028813e8abfab12) | 아르바이트 재화 반영 · 내부 처리 | ACT-008 | `feature/activity-job-reward` |
| [ACT-API-009](https://app.notion.com/p/a960e5663625825c845e01c3d54c78c6) | 휴식 처리 | ACT-009 | `feature/activity-rest` |
| [ACT-API-010](https://app.notion.com/p/6500e566362583758c31015aaca0692b) | 간식 주기 | ACT-010 | `feature/activity-snack` |
| [ACT-API-011](https://app.notion.com/p/abb0e566362582958969011be6a73cfb) | 진행 중 행동칸 조회(이어 풀기) | ACT-011 | `feature/activity-resume` |
| [ACT-API-012](https://app.notion.com/p/7e80e56636258224b4de81cb2f97bf06) | 스트레스 방어권 켜기·끄기 | ACT-012 | `feature/activity-stress-shield` |
| [ACT-API-013](https://app.notion.com/p/d980e566362582aca64e819d686baa87) | 인벤토리 조회 | ACT-010, SHP-004, SHP-006 | `feature/inventory-list` |

<a id="rel"></a>
### 대화·생존 · 6건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [REL-API-001](https://app.notion.com/p/4180e5663625834c8df401e08990f733) | 감정 상태 판정 · 내부 처리 | REL-002, REL-003 | `feature/relationship-emotion` |
| [REL-API-002](https://app.notion.com/p/3790e5663625828d9679011cadc3bf03) | 딸 챗봇 질문 | REL-003, ACT-009 | `feature/chat-question` |
| [REL-API-003](https://app.notion.com/p/25a0e566362582d29e7e81ac1bc50c7f) | 미접속 호감도 반영 · 내부 처리 | REL-004 | `feature/relationship-inactivity` |
| [REL-API-004](https://app.notion.com/p/fbb0e56636258330b8fb818e501d0cdb) | 가출 판정 · 내부 처리 | REL-005 | `feature/relationship-runaway` |
| [REL-API-005](https://app.notion.com/p/f750e5663625827a88b281e1aaaf966f) | 복귀 처리 | REL-006 | `feature/relationship-return` |
| [REL-API-006](https://app.notion.com/p/8eb0e56636258378912e0110d3796cc0) | 가출 중 다음 달 진행 | REL-005, REL-006, SCH-002, SCH-003 | `feature/relationship-runaway-next-month` |

<a id="fes"></a>
### 수확제 · 16건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [FES-API-001](https://app.notion.com/p/f320e566362583e8ae1281ba89a49c29) | 연간 수확제 종목 선택 | FES-001 | `feature/festival-play` |
| [FES-API-001-GET](https://app.notion.com/p/cdc0e566362582a6a45281264498f882) | 수확제 종목 조회 | FES-001 | `feature/festival-event-list` |
| [FES-API-002](https://app.notion.com/p/e840e566362583758d07811a840d4691) | 스피드 빙고 선택 결과 제출 | FES-002 | `feature/festival-bingo-submit` |
| [FES-API-002-GET](https://app.notion.com/p/a680e56636258324b2d4010a07549d79) | 스피드 빙고 콘텐츠 조회 | FES-002 | `feature/festival-bingo-content` |
| [FES-API-003](https://app.notion.com/p/78b0e566362582b4969c011301b4b569) | 핀포인트 답 제출 | FES-003 | `feature/festival-pinpoint-submit` |
| [FES-API-003-GET](https://app.notion.com/p/d8b0e56636258399aa52814a553bcafa) | 핀포인트 문제 조회 | FES-003 | `feature/festival-pinpoint-question` |
| [FES-API-004](https://app.notion.com/p/7e70e566362582b3974c81e4ac1c0023) | 스피드벨 타격 제출 | FES-004 | `feature/festival-bell-submit` |
| [FES-API-004-GET](https://app.notion.com/p/8bc0e56636258333936981853227761d) | 스피드벨 카드 조회 | FES-004 | `feature/festival-bell-cards` |
| [FES-API-005](https://app.notion.com/p/8770e5663625831e86c8814dcbc800d4) | 워드 퍼즐 결과 제출 | FES-005 | `feature/festival-puzzle-submit` |
| [FES-API-005-GET](https://app.notion.com/p/fbc0e566362583c0a18481ca381cf90b) | 워드 퍼즐 문제 조회 | FES-005 | `feature/festival-puzzle-question` |
| [FES-API-006](https://app.notion.com/p/5010e566362582148a390118f8cc4b2d) | 수확제 등급 및 보상 반영 · 내부 처리 | FES-006 | `feature/festival-reward` |
| [FES-API-007](https://app.notion.com/p/aaa0e56636258292a8c30105c588f43a) | 수확제 건너뛰기 | FES-001 | `feature/festival-skip` |
| [FES-API-008](https://app.notion.com/p/9aa0e56636258223b89981b0dea5529a) | 토너먼트 대진 조회 | FES-008 | `feature/festival-bracket-view` |
| [FES-API-009](https://app.notion.com/p/a450e566362583459ebd014d80c663a0) | 대진 및 상대 생성 · 내부 처리 | FES-008 | `feature/festival-bracket-create` |
| [FES-API-010](https://app.notion.com/p/8a50e566362582e9825c81d09280b6f7) | 수확제 문제 다시 만들기 | FES-007 | `feature/festival-regenerate` |
| [FES-API-011](https://app.notion.com/p/1250e5663625834f913c01c0fdd7174f) | 수확제 경기 기권 | FES-001, FES-006 | `feature/festival-forfeit` |

<a id="end"></a>
### 엔딩 · 3건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [END-API-001](https://app.notion.com/p/3790e566362582e78e70014267208dec) | 엔딩 판정 및 잠금 표시 · 내부 처리 | END-001, END-002 | `feature/ending-evaluation` |
| [END-API-002](https://app.notion.com/p/9070e56636258231b2b881426104d43b) | 엔딩 결과 조회 | END-001, END-002 | `feature/ending-result` |
| [END-API-003](https://app.notion.com/p/ea20e566362583cc87c60140cabb33ee) | 엔딩 후 과목 자료 처리 · 내부 처리 | END-003 | `feature/ending-subject-cleanup` |

<a id="shp"></a>
### 상점·꾸미기 · 9건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [SHP-API-001](https://app.notion.com/p/f490e566362583c696f40115d80d2872) | 상점 목록 조회 | SHP-001, SHP-002 | `feature/shop-list` |
| [SHP-API-002](https://app.notion.com/p/1f90e566362582c1b1110174f5a9ad83) | 인게임 상품 구매 | SHP-003 | `feature/shop-purchase` |
| [SHP-API-003](https://app.notion.com/p/eb30e566362582c7828d81c38d684deb) | 보따리 확률 조회 | SHP-007 | `feature/shop-bundle-odds` |
| [SHP-API-004](https://app.notion.com/p/2b00e566362582fcbfab01eda7925e07) | 보따리 구매·개봉 | SHP-007 | `feature/shop-bundle-open` |
| [SHP-API-005](https://app.notion.com/p/6260e56636258239a879819d50b305ca) | 아이템 사용 | SHP-006 | `feature/item-use` |
| [SHP-API-006](https://app.notion.com/p/8b80e5663625833580360105cd069190) | 방 조회 | SHP-004 | `feature/room-view` |
| [SHP-API-007](https://app.notion.com/p/3260e56636258236a75901e6d90f38bc) | 가구 배치 | SHP-004 | `feature/room-furniture-place` |
| [SHP-API-008](https://app.notion.com/p/8a00e5663625836ea10b0145b605a7e9) | 옷장 조회 | SHP-005 | `feature/wardrobe-view` |
| [SHP-API-009](https://app.notion.com/p/9390e566362583a29ce6011cc399686d) | 외형 적용 | SHP-005 | `feature/wardrobe-apply` |

<a id="sub"></a>
### 구독 · 3건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [SUB-API-001](https://app.notion.com/p/a290e56636258239bb9601448ddcd162) | 월간 구독 혜택 적용 · 내부 처리 | SUB-001 | `feature/subscription-benefits` |
| [SUB-API-002](https://app.notion.com/p/d450e566362583bf98d101490d59fc1f) | 구독 만료 시 유지 과목 선택 | SUB-002 | `feature/subscription-subject-select` |
| [SUB-API-003](https://app.notion.com/p/5cf0e566362583d7b87301a8fc28c4b3) | 구독 신청(모의 결제) | SUB-001 | `feature/subscription-apply` |

<a id="rnk"></a>
### 랭킹 · 2건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [RNK-API-001](https://app.notion.com/p/1460e566362583558cf701ea8b1a0b72) | 그룹 랭킹 조회 | RNK-002 | `feature/ranking-group` |
| [RNK-API-002](https://app.notion.com/p/c2a0e566362583d3b3f40123d38fd573) | 티어·그룹 편성 및 월간 초기화 · 내부 처리 | RNK-001, RNK-002 | `feature/ranking-monthly-reset` |

<a id="dbg"></a>
### 디버그 · 4건

| API ID | 기능 | 관련 기능 ID | 브랜치명 |
| --- | --- | --- | --- |
| [DBG-API-001](https://app.notion.com/p/bc20e56636258233a59481198f2c8207) | 연차·월 이동 | DBG-001 | `feature/debug-date-change` |
| [DBG-API-002](https://app.notion.com/p/bc80e566362583898746819bfb183fdc) | 수치 주입 | DBG-001 | `feature/debug-stat-update` |
| [DBG-API-003](https://app.notion.com/p/35b0e56636258279ad73017214f31aaf) | 가출·엔딩 판정 실행 | DBG-001 | `feature/debug-outcome-check` |
| [DBG-API-004](https://app.notion.com/p/cdf0e5663625831bb2538178c8938e60) | 수확제 부문 실행 | DBG-001 | `feature/debug-festival-run` |
