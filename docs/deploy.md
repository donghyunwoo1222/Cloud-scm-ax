# Render Free · Supabase · Vercel 배포 안내

백엔드는 Render Singapore의 Free 인스턴스 1개, 데이터베이스는 Supabase(2026-12-06 접속 주소로 확인한 지역은 뭄바이 `ap-south-1`, Render와 지역이 달라 요청마다 지연이 조금 늘 수 있다), 프런트엔드는 Vercel에 둔다. 환경 변수의 실제 비밀값은 각 서비스의 설정 화면 또는 내 PC의 현재 셸에만 넣는다. 아래 주소와 접속 형식은 예시다.

## 환경 변수

### 백엔드 · Render

| 이름 | 필수 여부 | 설명 |
| --- | --- | --- |
| `APP_ENV` | 필수 | `production`. 운영 설정을 시작할 때 검사한다. |
| `COOKIE_SECURE` | 필수 | `true`. 로그인 쿠키를 HTTPS에서만 전송한다. |
| `SECRET_KEY` | 필수 | 로그인 토큰 서명용으로 새로 생성한 32자 이상의 임의 값. |
| `APP_BASE_URL` | 필수 | 사용자가 접속할 Vercel 프런트 주소. 예: `https://scm.example.invalid`. 메일 링크에도 쓰인다. |
| `DATABASE_URL` | 필수 | Supabase **Session pooler**의 5432번 포트. 예: `postgresql+psycopg://postgres.demo-ref:URL_ENCODED_PASSWORD@pooler.example.invalid:5432/postgres`. |
| `PGSSLMODE` | 이 가이드의 설정 | `require`. DB 접속을 TLS로 암호화한다. URL 쿼리 대신 별도 변수로 두면 데모 스크립트에서도 같은 URL 형식을 쓸 수 있다. |
| `MAIL_PROVIDER` | 필수 | 이 가이드에서는 `resend`. Resend에서 발신 도메인을 먼저 확인한다. |
| `RESEND_API_KEY` | Resend 사용 시 필수 | Resend API 키. |
| `RESEND_FROM` | Resend 사용 시 필수 | 확인한 도메인의 발신 주소. 예: `scm@example.invalid`. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` | SMTP를 선택할 때 필요 | `MAIL_PROVIDER=smtp`일 때 쓰는 호스트·포트·암호화 방식. 기본은 587과 `starttls`다. Render Free는 25·465·587번 SMTP 포트의 발신을 막으므로 이 가이드에서는 Resend HTTP API를 사용한다. |
| `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | SMTP를 선택할 때 필요 | 메일 서버 계정·비밀번호·발신 주소. 계정이 필요한 SMTP 서버에서 설정한다. |
| `ADMIN_OTP_ENABLED` | 선택 | 기본 `true`. 관리자 로그인에 메일 인증코드를 요구한다. |
| `SIGNUP_RATE_LIMIT_ENABLED` | 운영 필수 | `true`. 기본은 `false`라 안 켜면 회사 가입이 무제한이다(가입 메일 발송 한도도 소진될 수 있다). |
| `SIGNUP_RATE_LIMIT_MAX_ATTEMPTS`, `SIGNUP_RATE_LIMIT_WINDOW_SECONDS` | 선택 | 기본 시간당(3600초) IP별 5회. |
| `TRUSTED_PROXY_COUNT` | 운영 필수 | 기본 `0`이면 모든 가입이 Vercel 주소 하나로 보여 전 세계가 한도를 나눠 쓴다. 브라우저 → Vercel → Render 구조라 `1`~`3` 중 하나가 맞을 것이다. 값은 미리 단정하지 않고, 배포 후 8단계 "가입 제한 확인"에서 두 네트워크로 시험해 정한다. |
| `API_DOCS_ENABLED` | 선택 | 운영 기본 `false`. `true`면 API 문서가 공개된다. |
| `FX_ENABLED` | 선택 | 기본 `false`. 외화 발주서의 문서·엑셀·메일을 열 때 `true`로 설정한다. |
| `DB_POOL_SIZE` | 선택 | 기본 `5`, 1 이상의 정수. 재사용할 연결 수다. |
| `DB_MAX_OVERFLOW` | 선택 | 기본 `5`, 0 이상의 정수. 바쁠 때 임시로 더 쓸 수 있는 연결 수다. |
| `DB_POOL_RECYCLE` | 선택 | 기본 `1800`, 0 이상의 정수(초). 오래된 연결은 다음 대여 때 교체한다. |
| `PORT` | Render에서 자동 제공 | Docker 시작 명령이 이 포트에서 Uvicorn 워커 1개를 실행한다. |

DB 풀은 접속을 여러 요청이 재사용할 수 있게 보관하는 묶음이다. 기본값으로 워커 1개가 동시에 빌려줄 수 있는 앱 연결은 최대 10개(기본 5개 + 임시 5개)다.

### 프런트엔드 · Vercel

| 이름 | 필수 여부 | 설명 |
| --- | --- | --- |
| `BACKEND_URL` | 필수 | Render 백엔드의 HTTPS 주소. 예: `https://scm-api.example.invalid`. 끝에 슬래시나 `/api`를 붙이지 않는다. Vercel이 브라우저의 `/api/*` 요청을 이 주소로 전달한다. |
| `NEXT_PUBLIC_FX_ENABLED` | 선택 | 기본 `false`. 외화 발주를 켤 때 Render의 `FX_ENABLED`와 함께 `true`로 바꾸고 프런트를 다시 빌드한다. |

## 배포 순서

1. **Supabase 프로젝트 생성.** Free 프로젝트를 만들고 가능한 경우 Render와 같은 싱가포르 리전을 선택한다. 대시보드에서 **Connect → Session pooler**를 열어 호스트·사용자명·DB 이름을 확인한다. 표시된 주소의 접두사를 `postgresql+psycopg://`로 바꾸고 포트가 `5432`인지 확인한다. 비밀번호에 `@` 같은 특수문자가 있으면 URL 인코딩한다(예: `@` → `%40`). [Supabase 연결 안내](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. **내 PC에서 마이그레이션 실행.** 마이그레이션은 DB 표를 만드는 변경 기록이다. 저장소의 `backend`에서 Python 3.14 가상환경을 활성화하고 `python -m pip install -r requirements.txt`를 실행한다. 현재 셸에 대상 Supabase 프로젝트의 `DATABASE_URL`, `PGSSLMODE=require`, 로컬 실행용 `SECRET_KEY`, `APP_ENV=development`를 설정한다. 접속 대상 프로젝트를 확인한 후 `python -m alembic upgrade head`를 실행한다. `python -m alembic current`로 적용한 버전을 확인한다. 새 버전의 스키마를 적용할 때도 이 명령을 내 PC에서 먼저 실행한다.
3. **데모 데이터 생성.** 시연용 프로젝트에서 같은 셸에 `ALLOW_DEMO_HOST`를 설정한다. 값은 DB URL의 풀러 호스트만 복사한다(포트 제외). `python -m scripts.demo_data`를 실행하면 시연 회사가 생긴다. 로그인 가능한 시연 담당자가 필요하면 최초 실행 전에 `DEMO_ADMIN_PASSWORD`와 `DEMO_STAFF_PASSWORD`를 각기 다른 임의 값으로 설정하고 대신 `python -m scripts.demo_data --with-accounts`를 실행한다. 이 명령은 회사와 계정을 한 번만 생성한다. 데모 관리자는 인증코드를 받을 수 없는 예시 주소를 쓰므로, 운영 관리자 로그인은 실제 메일을 받을 수 있는 주소로 준비한다. 작업을 마치면 비밀값을 설정한 셸을 닫는다.
4. **Render 백엔드 생성.** GitHub 저장소의 배포 브랜치를 연결해 **Web Service → Docker → Singapore → Free**를 선택한다. Root Directory는 `backend`, Dockerfile은 그 폴더의 `Dockerfile`을 사용하고 Docker Command는 기본값으로 둔다. 인스턴스는 1개다. 위 표의 환경 변수를 등록하고 **Health Check Path**에 `/healthz`를 넣는다. 프런트의 확정 주소를 `APP_BASE_URL`에 넣는다. Vercel 생성 때 실제 주소가 달라지면 이 값을 수정하고 백엔드를 다시 배포한다. 백엔드 시작 명령에는 마이그레이션이 들어 있지 않다. [Render 웹 서비스](https://render.com/docs/web-services) · [Render 헬스체크](https://render.com/docs/health-checks)
5. **Vercel 프런트 연결.** 같은 저장소로 Next.js 프로젝트를 만들고 Root Directory에 `frontend`를 지정한다. Production 환경에 프런트 변수를 등록하고 배포한다. Render의 `APP_BASE_URL`이 최종 Vercel 주소와 일치하는지 확인한다. 프런트에는 회사 가입 화면이 없다. 가입은 `POST /api/v1/companies` API로만 한다(아래 "가입 API와 관리자 인증코드" 참고). 인증코드 메일 발송 경로(Resend 등)는 배포 환경에서 아직 시험하지 못했으므로, 실제 메일을 받을 수 있는 주소로 관리자를 만들어 로그인·인증코드 수신을 확인하기 전에는 동작한다고 단정하지 않는다. 데모 데이터를 보려면 3단계에서 만든 시연 담당자로 로그인한다. [Vercel 환경 변수](https://vercel.com/docs/environment-variables)
6. **헬스체크.** `curl.exe -i https://scm-api.example.invalid/healthz`와 `curl.exe -i https://scm-api.example.invalid/healthz/db`에서 예시 호스트를 Render 서비스 주소로 바꿔 실행한다. 두 경로 모두 로그인 없이 확인하며 정상은 빈 본문과 HTTP 200이다. 앞 경로는 앱만 확인한다. 뒤 경로는 DB에 `SELECT 1`을 실행하고 접속·쿼리 실패 시 빈 본문과 HTTP 503을 반환한다.
7. **외부 모니터 등록.** 무료 HTTP 모니터가 Render 주소의 `/healthz/db`를 15분보다 짧은 주기(예: 5분)로 호출하도록 설정한다. HTTP 요청은 Render Free의 휴면을 줄이고, 성공한 쿼리는 Supabase Free의 비활성 일시정지를 막기 위한 DB 활동을 만든다. 무료 한도와 모니터 장애에 따라 계속 가동된다는 보장은 없다. [Render Free 제한](https://render.com/docs/free) · [Supabase 일시정지](https://supabase.com/docs/guides/platform/free-project-pausing)

8. **가입 제한 확인.** 서로 다른 두 네트워크(예: 집 Wi-Fi와 휴대폰 데이터)에서 가입을 시도해 각자 따로 센지 본다. 한쪽의 5회 소진이 다른 쪽을 막으면 `TRUSTED_PROXY_COUNT`가 틀린 것이니 1·2·3 중 맞는 값으로 바꾸고 다시 배포한다.

## 가입 API와 관리자 인증코드

- **가입 API는 열려 있다.** `POST /api/v1/companies`는 로그인 없이 누구나 호출해 회사와 첫 관리자를 만들 수 있다. 막는 장치는 가입 속도 제한(`SIGNUP_RATE_LIMIT_ENABLED=true`, IP별 횟수 제한) 하나뿐이므로 운영에서는 반드시 켠다. IP를 올바르게 읽으려면 `TRUSTED_PROXY_COUNT`가 맞아야 한다(8단계).
- **관리자 인증코드 비상 스위치.** 관리자 로그인은 메일 인증코드를 요구한다. 메일 장애로 관리자가 로그인하지 못하면 Render에서 `ADMIN_OTP_ENABLED=false`로 바꿔 코드 없이 로그인하게 할 수 있다. 이는 비밀번호만으로 로그인되는 약해진 상태이므로 메일이 복구되면 즉시 `true`로 되돌린다. 꺼져 있으면 시작 때 경고 로그가 남는다.

## 슬랙 연결

슬랙 기능(봇에게 DM으로 발주 문장·조회 질문 보내기, 버튼으로 확인, 평일 아침 알림, 자주 주문하는 품목 자동 초안, 관리자 [승인] 버튼)은 코드에 들어 있지만 배포에서는 꺼져 있다(`SLACK_ENABLED` 기본 `false`). 켜려면 슬랙 앱을 만들고 Render 환경 변수를 채운다. 값(토큰·비밀)은 이 문서와 저장소에 적지 않고 슬랙 화면과 Render 화면에만 입력한다.

용어 한 줄 설명: **봇 토큰**은 앱이 슬랙에 메시지를 보낼 때 쓰는 열쇠, **Signing Secret**은 슬랙이 보낸 요청이 진짜인지 확인하는 비밀, **scope(권한)**는 봇이 할 수 있는 일의 목록, **Request URL**은 슬랙이 이벤트를 보내 줄 우리 서버 주소다.

### 1. 슬랙 앱에서 할 설정

[슬랙 앱 만들기](https://api.slack.com/apps)에서 앱을 만들고 워크스페이스에 설치한다. 아래는 코드가 실제로 쓰는 것만 적은 것이다(봇은 DM 받기, 메시지 보내기, 버튼 결과로 메시지 바꾸기, 누른 사람에게만 보이는 안내를 한다).

| 설정 위치 | 넣을 것 |
| --- | --- |
| OAuth & Permissions → Bot Token Scopes | `chat:write`(메시지 보내기·바꾸기), `im:history`(DM 글 읽기). |
| App Home | Messages Tab을 켜고 "Allow users to send Slash commands and messages from the messages tab"를 허용한다(사용자가 봇에게 DM을 보내려면 필요). |
| Event Subscriptions → Enable Events, Request URL | `https://<Render 백엔드 주소>/api/v1/slack/events` (예: `https://scm-api.example.invalid/api/v1/slack/events`). |
| Event Subscriptions → Subscribe to bot events | `message.im`(봇에게 온 DM). |
| Interactivity & Shortcuts → Interactivity, Request URL | `https://<Render 백엔드 주소>/api/v1/slack/interactions` (발주 [확인]·[취소] 버튼, 승인 대기 알림의 [승인] 버튼용). |

주의:

- 환경 변수를 Render에 넣고 **재배포한 뒤에** Request URL을 등록한다. 꺼져 있거나 `SLACK_SIGNING_SECRET`이 비면 이 두 경로는 404를 돌려주므로 등록 확인(Verified)이 실패한다.
- scope를 바꾸면 슬랙이 "Reinstall to Workspace"를 요구한다. 다시 설치해야 반영된다(봇 토큰은 그대로이거나 새로 나오니 Render 값을 확인한다).

### 2. Render 환경 변수 (이름만, 값은 Render 화면에서 입력)

| 이름 | 슬랙 화면에서 찾는 곳 | 설명 |
| --- | --- | --- |
| `SLACK_ENABLED` | 해당 없음 | `true`로 켜는 전체 스위치(비상 끄기). 기본 `false`. |
| `SLACK_TEAM_ID` | 워크스페이스 id(`T`로 시작) | 허용할 워크스페이스 하나. 비어 있으면 연결 코드를 발급하지 않고, 다른 워크스페이스의 이벤트는 무시한다. |
| `SLACK_BOT_TOKEN` | OAuth & Permissions → Bot User OAuth Token | 봇이 메시지를 보낼 때 쓴다. |
| `SLACK_SIGNING_SECRET` | Basic Information → App Credentials | 들어오는 요청의 서명 검증에 쓴다. 서명이 틀리면 401로 거절한다. |
| `SLACK_APP_TOKEN` | Basic Information → App-Level Tokens | **배포에서는 넣지 않는다.** Socket Mode(개발용)에서만 쓴다. |
| `INTERNAL_NOTIFY_TOKEN` | 해당 없음(직접 만든다) | 아침 알림 예약 실행(아래 5-1)이 내미는 공유 비밀. 32자 이상이어야 하고, 비었거나 짧으면 알림 경로가 닫힌다(404). 예) 내 PC에서 `openssl rand -hex 32`로 만든 64자. |

알림 글의 "웹에서 보기" 링크는 `APP_BASE_URL`(위 환경 변수)을 앞에 붙여 만든다. 비어 있으면 링크 없이 화면 이름만 안내한다.

챗봇 발주 문장 해석에는 LLM 설정(`LLM_ENABLED`, `CHAT_GUIDE_ENABLED`, `CHAT_ORDER_ENABLED` 등)도 필요하다. 이 항목들의 규칙과 비용 한도는 `CLAUDE.md`와 `backend/app/config.py`를 따르고, 슬랙 연결·도움말까지는 LLM 없이 동작한다.

### 3. Socket Mode와 HTTP 이벤트

- **HTTP 이벤트(배포용):** 슬랙이 우리 서버의 공개 주소로 요청을 보낸다. Render 백엔드 안에서 그대로 처리하므로 별도 프로세스가 필요 없다. **배포에서는 이 방식만 쓴다.**
- **Socket Mode(개발용):** 공개 주소가 없는 내 PC에서 슬랙과 웹소켓(계속 열어 둔 연결)으로 이벤트를 받는다. `SLACK_APP_TOKEN`과 별도 워커(`python -m app.slack_worker`)가 필요하다. Render Free에는 워커를 띄우지 않는다.
- 한 슬랙 앱에서 두 방식을 동시에 켜지 않는다. Socket Mode를 켜면 Request URL이 쓰이지 않는다. 배포용 앱은 Socket Mode를 꺼 둔다.

### 4. 한계: Render Free와 3초 제한

슬랙은 3초 안에 200 응답이 없으면 같은 이벤트를 다시 보낸다(바로·1분·5분). 코드는 응답을 먼저 보내고 처리를 뒤에서 하며 같은 이벤트는 한 번만 처리한다. 하지만 Render Free가 휴면(15분 무요청)에서 깨는 첫 요청은 최대 약 1분 걸려 슬랙이 요청을 놓친 것으로 보거나 재시도를 보낼 수 있다. 그 결과 **첫 DM은 답이 늦거나 한 번 빠질 수 있고**, 알림도 늦을 수 있다. 외부 모니터(위 7단계)로 깨워 두면 줄지만 보장하지는 않는다. 시연 직전에는 `/healthz`를 한 번 열어 깨운 뒤 시험한다.

### 5. 연결 확인 순서

1. Render에서 환경 변수를 넣고 재배포한 뒤, 슬랙 앱에 Request URL 두 곳을 등록하고 Verified 표시를 확인한다.
2. 웹에서 로그인해 왼쪽 메뉴 "회사 → 슬랙 연결"(`/slack`)을 열고 "연결 코드 받기"로 6자리 코드를 받는다(10분 안에 사용). "아직 켜져 있지 않아요" 안내가 나오면 `SLACK_ENABLED`·`SLACK_TEAM_ID` 값을 확인한다.
3. 슬랙에서 봇에게 DM으로 `연결 123456`처럼 받은 코드를 보낸다(코드는 화면의 복사 문구를 쓴다). 연결됨 답이 오고 웹 화면이 "연결됨"으로 바뀌면 성공이다.
4. DM으로 `도움말`을 보내 안내가 오는지 본다(서버가 직접 답하며 LLM을 쓰지 않는다).
5. LLM과 챗봇 발주를 켠 환경이라면 발주 문장을 보내 요약과 [확인]·[취소] 버튼이 오는지 본다. [확인]을 누르기 전에는 발주서가 만들어지지 않는다.
6. 아침 알림 예약 실행(아래)을 설정했다면 GitHub의 **Actions → slack-notify → Run workflow**로 한 번 수동 실행해 DM이 오는지 본다. 관리자로 연결했다면 승인 대기 알림의 [승인] 버튼을 눌러 확인 대화상자 → "승인했어요" 문구 → 웹 발주서가 "승인됨"인지 본다.

### 5-1. 아침 알림 예약 실행 (GitHub Actions)

Render Free에는 정해진 시각에 일을 시키는 기능(스케줄러)이 없다. 그래서 저장소의 `.github/workflows/slack-notify.yml`이 **평일(월~금) 한국 오전 9시**에 백엔드의 `POST /api/v1/internal/slack/notify`를 부른다. 한 번 불리면 슬랙을 연결한 사용자에게 아침 추천 요약, 납기 지난 발주, 승인 대기 발주(관리자만), 공급업체 회신을 DM으로 보낸다. 이때 자주 주문하는 품목(최근 90일 입고 완료 발주 3장 이상 + 오늘 추천 대상, 임시값)의 발주 초안(DRAFT)도 먼저 만든다. 초안만 만들고 승인·발송은 하지 않는다.

설정 순서:

1. 내 PC에서 32자 이상 무작위 값을 하나 만든다(예: `openssl rand -hex 32`). 이 값은 어디에도 적어 두지 않고 아래 두 곳에만 붙여 넣는다.
2. Render 환경 변수 `INTERNAL_NOTIFY_TOKEN`에 그 값을 넣고 재배포한다.
3. GitHub 저장소의 **Settings → Secrets and variables → Actions → New repository secret**에 두 개를 만든다.
   - `SLACK_NOTIFY_TOKEN`: 1번 값(Render의 `INTERNAL_NOTIFY_TOKEN`과 똑같아야 한다)
   - `BACKEND_URL`: Render 백엔드 주소, `https://`로 시작하고 끝에 `/` 없이(예: `https://scm-api.example.invalid`)
4. 위 6단계처럼 Run workflow로 한 번 시험한다. 성공하면 실행 기록 끝에 보낸 건수(예: `{"data": {"SENT": 2}}`)가 보인다.

알아 둘 것:

- **같은 날 두 번 불려도 한 번만 보낸다.** 서버가 날짜·사용자별 기록(`idempotency_keys`)으로 막고, 자동 초안도 이미 초안에 든 품목은 다시 만들지 않는다. 그래서 수동 실행으로 시험해도 그날 아침 알림이 두 번 가지 않는다(대신 시험한 날 아침 알림은 이미 보낸 것으로 친다).
- **시각이 늦거나 빠질 수 있다.** GitHub 예약 실행은 몰리는 시간대에 5~15분(드물게 더) 늦거나 건너뛸 수 있다. Render가 잠들어 있으면 첫 요청이 30~60초 걸리므로 작업이 30초 간격으로 5번까지 다시 시도한다.
- **오류 뜻:** 404는 `INTERNAL_NOTIFY_TOKEN`이 비었거나 32자보다 짧음, 401은 두 곳의 토큰 값이 다름, 슬랙이 꺼져 있으면(`SLACK_ENABLED=false` 또는 `SLACK_TEAM_ID` 비어 있음) 아무것도 보내지 않고 결과가 `{"data": {}}`로 나온다.
- **슬랙을 연결한 사람이 없는 회사**는 알림 대상이 아니라 자동 초안도 만들어지지 않는다.
- **멈추는 법:** GitHub의 Actions → slack-notify → `...` → Disable workflow. 또는 Render의 `INTERNAL_NOTIFY_TOKEN`을 지우면 경로가 닫힌다(404).

### 6. 되돌리는 법

Render에서 `SLACK_ENABLED=false`로 바꾸고 재배포(또는 환경 변수 저장 시 자동 재시작)한다. 두 슬랙 경로가 404가 되고 새 연결 코드도 발급되지 않는다. 이미 연결된 기록은 DB에 남으며(삭제는 사용자가 웹에서 "연결 해제"), 다시 켜면 그대로 쓸 수 있다. 토큰이 유출됐다면 슬랙 앱 화면에서 토큰을 다시 발급하고 Render 값을 바꾼다.

## 롤백

- **코드:** Render 서비스의 **Deploys**에서 직전 성공 배포를 골라 Rollback한다. 프런트는 Vercel의 이전 Production 배포를 Promote한다.
- **스키마:** 배포 직전에 Supabase 연결로 `pg_dump`를 내 PC에 받아 둔다(Free 플랜은 자동 백업에 기대지 않는다). 새 마이그레이션이 문제면 `python -m alembic downgrade -1`을 내 PC에서 실행하되, 데이터를 지우는 downgrade인지 먼저 읽는다. 어렵다면 덤프로 복원한다.
- **순서:** 마이그레이션은 이전 코드와 함께 동작하는 변경(컬럼 추가 등)을 먼저 적용하고, 코드를 올린 뒤, 문제 없을 때 정리 변경을 적용하면 코드 롤백이 스키마와 어긋나지 않는다.

## 보안 점검

- Next.js 응답은 `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, 기본 `Referrer-Policy: strict-origin-when-cross-origin`을 보낸다. 비밀번호 재설정과 공급업체 확인 화면은 `no-referrer`를 보낸다. 전체 CSP 도입은 화면의 스크립트·스타일 호환성 검증이 필요한 별도 작업이다.
- 비밀번호 재설정 토큰은 프런트 `/reset-password` 주소의 `token` 쿼리에 있다. Uvicorn은 요청 경로와 쿼리를 남기지만, 재설정 확인 API에는 토큰이 POST 본문으로 전달된다. 프런트 호스팅 로그와 브라우저 방문 기록에는 주소가 남을 수 있다. 백엔드에서도 접근 로그에 쿼리 기록을 끌 필요가 있으면 Uvicorn의 `--no-access-log`로 접근 로그 전체를 끌 수 있다.
- 발주·독촉 메일 실패 로그는 고정 코드만, 재설정·관리자 인증코드 메일 실패 로그는 예외 종류만 기록한다. 앱 DB 엔진은 SQLAlchemy 진단에서 SQL에 전달한 값을 숨긴다. 예상치 못한 오류의 DB 드라이버 원문과 호스팅 계층 로그는 별도로 확인해야 한다.

## 알려진 한계

- **휴면과 첫 접속.** Render Free는 15분간 들어오는 요청이 없으면 휴면에 들어간다. 다음 첫 접속에서 다시 뜨기까지 최대 약 1분을 예상한다. [Render Free 제한](https://render.com/docs/free)
- **재시작 시 메모리 제한 초기화.** 로그인 실패·잠금과 비밀번호 재설정 요청 횟수는 프로세스 메모리에 있어 재시작하면 초기화된다. 챗봇의 사용자별 분당 요청 제한도 초기화된다. DB에 기록하는 관리자 OTP 시도·재발송 횟수와 챗봇의 회사별 일일 집계는 유지된다.
- **영구 디스크 없음.** 컨테이너 로컬 디스크에 쓴 파일은 휴면·재시작·재배포 시 사라질 수 있다. 업무 데이터는 Supabase에 저장한다.
- **인스턴스 1개 고정.** Render Free 인스턴스 1개에 Uvicorn 워커 1개를 실행한다. 이 프로세스가 멈추면 다시 시작할 때까지 백엔드 요청을 처리할 수 없다.
