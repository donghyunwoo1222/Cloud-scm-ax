# API 설계: 엔드포인트·권한·오류 규칙

2026-11-03 (초안, 검토 전)

## 설계 원칙

이 문서는 ERD의 7개 표와 확정된 업무 규칙(R1\~R10)을 화면이 부를 수 있는 API로 옮긴다. 기술 스택은 FastAPI로 임시 확정했지만(아키텍처 문서), 여기서는 스택과 무관한 REST 형태로 적는다. "확정"은 사용자가 정한 것, "임시 확정"은 사용자가 판단을 맡겨 정한 것이라 나중에 바꿀 수 있고, "제안"은 이 초안에서 고른 것이라 검토 후 바뀔 수 있다.

| 항목 | 내용 | 상태 |
| --- | --- | --- |
| 방식 | REST, JSON. 경로는 `/api/v1/` 뒤에 복수 명사 | 임시 확정 |
| 회사 분리 | 요청에 company\_id를 받지 않는다. 로그인한 사용자의 회사를 서버가 모든 조회·저장에 붙인다(R1) | 확정 |
| 인증 | 이메일과 비밀번호로 로그인하면 서버가 토큰을 쿠키로 내려주고, 브라우저가 이후 요청마다 자동으로 보낸다. 토큰에서 사용자·회사·역할을 읽는다. 쿠키는 httpOnly, SameSite=Lax, 배포 환경에서는 Secure | 확정 |
| 요청 주소 | 브라우저는 Next.js 주소로만 요청하고, Next.js가 `/api/*`를 FastAPI로 전달한다(rewrites). 브라우저 입장에서 같은 주소라 CORS 설정이 필요 없다 | 확정 |
| CSRF 방어 | 상태를 바꾸는 요청은 POST/PATCH만 쓰고, GET은 읽기만 한다 | 확정 |
| 재고 | 재고를 직접 고치는 API는 없다. 입출고 이력을 등록해야만 재고가 바뀐다(R2) | 확정 |
| 음수 재고 | 출고·재고 조정·정정 등록은 서버 트랜잭션 안에서 그 품목 줄을 잠그고 합계를 확인한 뒤 저장한다(R3) | 확정 |
| 삭제 | 공급업체·품목은 삭제하지 않고 항상 비활성(`is_active`)으로 바꾼다. 삭제 기능(DELETE)은 없다 | 확정 |
| 비활성 범위 | 비활성은 새 발주에만 안 나온다: 새 발주서 작성·품목 추가·추천 목록·초안 생성에서 제외, 비활성이 든 DRAFT는 승인 때 막음. 출고·조정·정정, 이미 ORDERED인 발주의 입고, 발주 없는 직접 입고는 허용(반품처럼 발주 없이 돌아오는 물건도 받아야 한다) | 확정 |
| 이력 수정 | 입출고 이력은 수정·삭제 API를 두지 않는다. 잘못 넣은 건 정정 이력(`POST /inventory-movements/{id}/corrections`)으로 바로잡는다 | 확정 |
| 소수와 올림 | 일평균·재주문점·비교는 소수 그대로 계산하고, 최종 추천 수량만 올림(ceil)한다. 화면·이유 문구의 일평균은 소수 첫째 자리까지 표시 | 확정 |
| 성공 응답 | `{"data": …}` 형태. 목록은 `data`에 배열, `meta`에 쪽수 정보 `{"page", "page_size", "total"}`(#24) | 임시 확정 |
| 오류 응답 | `{"error": {"code": "…", "message": "…", "details": …}}`. code는 영문 대문자 이름, message는 화면에 그대로 보여줄 한국어 | 임시 확정 |
| 날짜·시간 | ISO 8601 문자열. "최근 30일" 같은 날짜 경계는 회사 시간대(기본 Asia/Seoul) 기준 | 임시 확정 |
| 목록 | `page`, `page_size`(기본 20, 최대 100), `q`(검색어)와 필터를 쿼리로 받는다. 정렬은 최신순. 비활성 행은 기본으로 숨기고 `include_inactive=true`일 때 포함한다(#24) | 임시 확정 |
| sku_id·sku_code | `sku_id`는 `products.id`이고 재고·입출고·발주·추천은 이 번호로만 연결한다. `sku_code`는 `products.sku`이고 검색·표시용이다. 옵션(color·size·spec)·group_code는 속성이며, `q` 검색은 품목명·SKU·group_code·옵션에 걸리고 `group_code` 파라미터는 정확 일치로 거른다(/products·/stock, #178) | 확정 |
| SKU | 앞뒤 공백을 지우고 대문자로 바꿔 저장·비교한다(`ts-bk-m`과 `TS-BK-M`은 같은 품목, #26) | 임시 확정 |
| 공급업체명 | 앞뒤 공백만 지우고 대소문자는 구분한다(한글 이름이 대부분이라 바꾸지 않음, #26) | 임시 확정 |

회사 분리를 요청에서 받지 않는 이유는 간단하다. 요청에 company\_id를 넣게 하면 다른 회사 값을 넣어 보는 일이 가능해지고, 서버가 그때마다 막아야 한다. 토큰에서 읽으면 그 경로 자체가 없어진다. 존재하지 않는 id와 다른 회사의 id는 둘 다 404로 답해, 다른 회사 데이터가 있는지조차 알 수 없게 한다(S8).

## 엔드포인트 목록

기능(F1\~F8)별로 묶었다. 역할은 두 개다(임시 확정): 관리자 ADMIN(승인·계정 관리 가능), 담당자 STAFF(구매·재고·입출고 담당). 권한은 인터뷰 결과를 반영하기 전까지 모두 임시 확정이다. `{id}`는 경로 자리표시자다.

| 기능 | 방식과 경로 | 하는 일 | 허용 역할 |
| --- | --- | --- | --- |
| F1 회사·사용자 | POST /companies | 회사와 처음 관리자 계정 등록 | 누구나(로그인 전) |
| F1 | POST /auth/login, POST /auth/logout | 로그인·로그아웃 | 누구나 |
| F1 | POST /auth/otp/verify, POST /auth/otp/resend | 관리자 로그인 메일 인증코드 확인·재발송. 임시 토큰은 otp_pending 쿠키(브라우저가 이 경로에만 자동으로 보냄) (#179) | 비밀번호 단계를 통과한 관리자 |
| F1 | GET /me | 내 정보·회사·역할 | 둘 다 |
| 자동화 슬랙 연결 | GET /slack/link, POST /slack/link/code, POST /slack/link/unlink | 내 슬랙 연결 상태, 6자리 연결 코드 발급(10분, 원문은 응답에만), 연결 해제. 자기 연결만 다루고 회사·사용자는 토큰에서만. 슬랙이 꺼져 있으면 발급은 503 `SLACK_DISABLED`, 이미 연결이면 409 `SLACK_ALREADY_LINKED`, 해제는 언제나 된다 (#197) | 둘 다 |
| 자동화 챗봇 조회 도구 | POST /chat/tools | 챗봇이 LLM 으로 읽기 전용 조회 도구와 인자만 고르고, 서버가 검사·실행·표 작성을 맡는다(조회 결과는 LLM 에 돌려보내지 않는다, #388). 선택 본문 `with_guide`(기본 false)를 켜면 사용법 질문(GUIDE)에 안내 답까지 한 응답으로 준다(아래 "조회 도구 챗봇 with_guide"). 스위치 CHAT_GUIDE_ENABLED·LLM 스위치 | 둘 다 |
| 자동화 챗봇 발주(웹) | POST /chat/orders, POST /chat/orders/confirm, POST /chat/orders/cancel | 슬랙 채팅 발주와 같은 제안 → 확정 → 취소를 웹 채널로 부른다(#314). **발주서 초안(DRAFT)만** 만들고 승인·발주는 하지 않는다. 스위치 `CHAT_GUIDE_ENABLED` 와 `CHAT_ORDER_ENABLED` 둘 다 켜져야 하고(꺼지면 503 `CHAT_DISABLED`) LLM 스위치·한도도 적용된다. 요청 `/chat/orders` `{"question": "글"}` → 응답 `{"outcome": "OK\|NO_LINES\|NO_ITEMS\|NOT_LINKED\|LLM_*", "message": 요약·제외 사유 글, "lines": [{"n", "product", "quantity"}], "token": 확인 토큰\|null, "expires_at": 시각\|null}`(제안만 LLM 호출, 아무것도 저장하지 않음, 토큰 30분). 요청 `/confirm`·`/cancel` `{"token": "…"}` → 확정 응답 `{"outcome", "message", "purchase_orders": [{"id", "po_number", "path"}]}`, 취소 응답 `{"outcome", "message"}`. 같은 토큰은 한 번만(nonce). **이미 발주서에 든 품목 거르기(웹만)**: 제안에서 승인됨(APPROVED) 발주서에 든 품목은 "이미 승인된 발주서에 있어 제외했어요" 사유와 함께 `message`에 적고 `lines`에서 뺀다. 확정은 잠금 뒤 같은 품목이 다른 작성 중·승인됨 발주서에 있으면 `outcome` `BLOCKED_ALREADY_IN_ORDER`(같은 업체 초안 중복은 `BLOCKED_DUPLICATE_ITEM`)로 막고 만든 초안과 1회용 키를 되돌린다(HTTP 는 200, 코드로 분기). 슬랙 동작은 그대로 | 둘 다 |
| 자동화 안내 챗봇 | POST /chat/guide, GET /chat/guide/toc, POST /chat/guide/feedback | 사용 안내서(`backend/app/guide/guide.md`)만 근거로 사용법 질문에 답한다(#199). 아래 "안내 챗봇" 참고. 목차는 LLM 을 부르지 않고 스위치가 꺼져도 응답한다 | 둘 다 |
| 자동화 슬랙 받는 문 | POST /slack/events | 슬랙 Events API 가 부르는 경로(배포용, 개발은 Socket Mode 워커). 로그인 대신 슬랙 서명(`X-Slack-Signature`, 5분 넘은 시각 거부)을 원문 본문으로 검증하고 실패하면 401 `SLACK_BAD_SIGNATURE`. 슬랙이 꺼져 있거나 서명 키가 없으면 404. `url_verification` 은 challenge 를 돌려주고, 나머지는 바로 200 을 보낸 뒤 뒤에서 처리한다(3초 안에 답, event_id 로 한 번만). DM "연결 123456" → 연결 코드 확인. 연결된 사용자의 그 밖의 글은 채팅 발주(`chat_order.propose`)로 보내 요약 + [확인][취소] 버튼으로 답한다("취소"·"도움말"은 서버가 직접 답하고 LLM 을 부르지 않으며, 사람별 분당 3회 제한은 서버 메모리). 회사는 `slack_links` 행에서만 (#197) | 슬랙(서명) |
| 자동화 슬랙 버튼 받는 문 | POST /slack/interactions | 슬랙 버튼(block_actions)이 부르는 경로(배포용, 개발은 Socket Mode 워커의 interactive). 본문은 `application/x-www-form-urlencoded` 의 `payload` 칸(JSON). 서명 검증·404·401 규칙은 /slack/events 와 같고, 본문을 읽을 수 없으면 400 `BAD_REQUEST`. 바로 200 을 보낸 뒤 뒤에서(별도 DB 세션) 처리한다. [확인]→`chat_order.confirm`(초안만 생성), [취소]→`cancel`. 누른 사람·회사는 `slack_links` 행에서만 알아내고, 버튼 value 에는 서명된 토큰만 있다. 처리 뒤 `chat.update` 로 버튼을 결과 문구로 바꾸되(보조), 두 번 클릭은 서버의 nonce 가 막는다. 다른 사람이 누르면 누른 사람에게만 보이는 안내 (#197) | 슬랙(서명) |
| 자동화 아침 추천 알림 | (경로 없음) 명령 `python -m app.slack_digest` | 바깥 예약 실행(배포 #43, 서울 9시)이 하루 한 번 부르는 일회성 명령. 연결된 활성 사용자에게 오늘의 추천을 슬랙 DM 으로 보낸다(웹 추천 계산 그대로, 최대 10줄, 넘치면 "외 N개"). 추천 0개면 안 보낸다. 링크는 `APP_BASE_URL` 이 https:// 로 시작할 때만 `/recommendations`. 사람마다 `idempotency_keys`(`slack:digest`, `날짜:user_id`)로 하루 한 통, 보낸 뒤에만 확정(실패하면 다시 실행 때 그 사람만). 종료 코드 1 = 실패 있음. 읽기·알림만. 채널별 역할과 알림 링크 규칙은 [channels-and-deeplinks.md](./channels-and-deeplinks.md) 참고 (#197, #198) | (명령) |
| 자동화 회사 정보 | GET /company, PATCH /company | 우리 회사 정보(사업자번호·대표자·주소·연락처) 조회·수정. 경로·본문에 회사 번호가 없고 토큰의 회사만 쓴다 (#156) | 조회 둘 다, 수정 관리자 |
| F1 | GET /users, POST /users, PATCH /users/{id} | 직원 목록, 이메일·임시 비밀번호로 계정 생성, 역할·비활성 변경 | 관리자 |
| F2 공급업체 | GET /suppliers, POST /suppliers | 목록(비활성 제외·포함 선택), 등록(리드타임 0 이상 정수) | 둘 다 |
| F2 | GET /suppliers/{id}, PATCH /suppliers/{id} | 상세, 수정·비활성 | 둘 다 |
| F3 품목 | GET /products, POST /products | 목록(`default_supplier_id`로 기본 공급업체 필터, `sort`=`unit_cost`·`safety_stock`·`lead_time`, 앞에 `-`면 큰 순, 쪽 나누기 전 정렬·같은 값은 최신순, 그 밖 422, #456), 등록(기본 공급업체 필수) | 둘 다 |
| F3 | GET /products/{id}, PATCH /products/{id} | 상세, 수정·비활성. 등록·수정은 같은 그룹 코드 안 활성 품목끼리 색상·사이즈·규격(대소문자 무시) 조합이 같으면 409 `DUPLICATE_OPTION`(그룹 없음·비활성은 비교 안 함, 수정은 옵션·그룹·활성 칸을 바꿀 때만 검사) | 둘 다 |
| F4 입출고 | POST /inventory-movements | 직접 입고, 출고(판매·폐기·기타), 재고 조정 등록. movement\_type으로 구분 | 둘 다 |
| F4 | POST /inventory-movements/{id}/corrections | 잘못 넣은 이력 {id}를 정정(CORRECTION 등록) | 둘 다 |
| F4 | GET /inventory-movements | 이력 조회(품목·유형(여러 개 가능)·기간 필터, 정렬: 입출고일순 또는 등록순) | 둘 다 |
| 자동화 판매 가져오기 | POST /sales-imports/inspect, POST /sales-imports/suggest, POST /sales-imports/preview, POST /sales-imports | 주문 파일(CSV·.xlsx) 열 확인, 미리보기, SALE 이력 일괄 반영 (#154, MVP 이후) | 둘 다 |
| 자동화 품목·입고 가져오기 | POST /receipt-imports/inspect, POST /receipt-imports/suggest, POST /receipt-imports/preview, POST /receipt-imports | 입고·품목 파일로 새 품목 등록 + 직접 입고 일괄 반영 (#155, MVP 이후) | 둘 다 |
| 자동화 품목 마스터 가져오기 | POST /product-imports/inspect, POST /product-imports/suggest, POST /product-imports/preview, POST /product-imports | 품목 파일로 신규 등록·기존 품목 수정(재고 이동은 만들지 않음, #189) | 둘 다 |
| 재고 실사 일괄 조정 | GET /stock-counts/sheet?format=xlsx\|csv, POST /stock-counts/preview, POST /stock-counts | 실사표 내려받기, 실제 수량 파일 미리보기, 차이 품목만 ADJUSTMENT 일괄 반영 (#420, MVP 이후) | 둘 다 |
| 자동화 템플릿 | GET /import-templates/{products\|sales}.{xlsx\|csv} | 머리글 + 예시 한 줄이 든 가져오기 템플릿 내려받기(#189). 그 밖의 이름은 404 | 둘 다 |
| F5 현재 재고 | GET /stock, GET /stock/{product\_id} | 품목별 현재고(이력 합계)와 안전재고. 발주 진행 중 수량(`in_transit`), 상태(`status`: 가용재고 ≤ 재주문점이면 SHORTAGE, 추천 제외 품목은 UNKNOWN + `status_reason`, 비활성은 null, 추천과 같은 계산, #76). `q`(최대 100자)는 공백을 다듬어 SKU·품목명 부분 일치 검색에 사용한다(대소문자 무시, `%`·`_`는 글자 그대로). `status`와 함께 주면 두 조건으로 거른 뒤 쪽을 나눈다. `sort`=`current_stock`·`in_transit`·`safety_stock`·`stock_value`(앞에 `-`면 큰 순, 그 밖 422, #456): 조건에 맞는 전체를 계산해 정렬한 뒤 쪽을 나눈다. 같은 값은 최신순, `stock_value`가 null이면 방향과 상관없이 맨 뒤. | 둘 다 |
| F5 재고 추이 | GET /stock/{product\_id}/trend | 서울 기준 오늘 포함 30일의 품목별 마감 재고와 입고 기록 (#126) | 둘 다 |
| F6 발주 | GET /purchase-orders, POST /purchase-orders | 목록(`supplier_id`·`status`·`receipt_due`·`tax_invoice` 필터, `q` 발주번호 부분 검색), DRAFT 발주서 만들기(직접). 응답의 `has_receipts`는 전량 정정된 입고 이력도 포함한다. 발주서 응답(목록·상세·상태 변경·추천 초안)의 `allowed_actions`는 로그인한 사용자가 지금 할 수 있는 동작 목록(`edit, approve, order, cancel, email, receive, document` 중, 역할 반영)이며 화면 버튼은 이것을 따른다(`state-machines.md` 4절). | 둘 다 |
| F6 | POST /purchase-orders/price-check | 단가 변동 경고(#283). 읽기만 한다(줄이 여러 개라 본문을 받는 POST). 본문 `{"supplier_id", "items": [{"product_id", "unit_price"(원, 비우면 null)}]}`(1~2,000줄, 발주서 줄 수 상한과 같다). 저장·승인은 막지 않는다 | 둘 다 |
| F6 | GET /purchase-orders/{id}, PATCH /purchase-orders/{id} | 상세, DRAFT 일 때만 품목·수량 수정 | 둘 다 |
| 자동화 발주서 문서 | GET /purchase-orders/{id}/document, GET /purchase-orders/{id}/document.xlsx | 승인 이후(APPROVED·ORDERED·RECEIVED) 발주서의 문서 값(수신처·발주처·품목표·금액·한글 금액·발주 조건)과 같은 값의 엑셀 파일 (#157) | 둘 다 |
| 자동화 메일 발송 | GET /purchase-orders/{id}/email, POST /purchase-orders/{id}/email | 메일 미리보기(받는 사람·답장 주소·제목·기본 앞머리·고정 본문·첨부 이름)와 발송(성공하면 APPROVED → ORDERED, 발송 기록 저장) (#158) | 둘 다 |
| F6 | POST /purchase-orders/{id}/approve | DRAFT → APPROVED | 관리자 |
| F6 | POST /purchase-orders/{id}/order | APPROVED → ORDERED(공급업체에 발주했음 표시) | 둘 다 |
| F6 | POST /purchase-orders/{id}/receipts | 발주 품목 입고(부분 가능). 이력 등록 + 상태 갱신을 한 번에 | 둘 다 |
| F6 | POST /purchase-orders/{id}/cancel | 입고 이력이 없는 발주만 취소. 선택 본문 `{"reason": "사유(500자 이하)"}`, 발주함(ORDERED) 취소는 사유 필수(없거나 공백이면 422) | 둘 다 |
| F6 | GET /purchase-orders/{id}/change-log | 발주서 변경 이력(#181): DRAFT 수정·상태 변경의 변경 전·후 값, 수정자 이름(이메일 없음), 시각, 사유. 최신순, 쪽 나누기. 다른 회사 404. 수정·삭제 API는 없다 | 둘 다 |
| F6 | GET /purchase-orders/{id}/reminder, POST /purchase-orders/{id}/reminder | 납기 지연 독촉 메일 미리보기와 발송(#269). 발주서 상태·`emailed_*`·변경 이력은 그대로, `po_email_log`(REMINDER)에만 기록. `PO_REMINDER_ENABLED` 가 꺼지면 503 | 둘 다 |
| F6 | GET /purchase-orders/{id}/reorder, POST /purchase-orders/{id}/reorder | 이 발주서로 새 초안(#188). GET 은 복사될 줄·제외될 줄(비활성)·이 업체의 기존 초안을 미리 보여 준다(읽기만). POST 는 원본 상태와 상관없이(원본이 DRAFT 면 그 자체가 기존 초안이라 409) 새 DRAFT 를 만들고 `source_po_id`를 남긴다. 품목·수량만 복사하고 단가·환산계수·최소 주문량은 지금 품목으로 새로 스냅샷, 납기·메모·환율·외화 값·운송비·부대비용 금액은 복사하지 않으며(항상 KRW) 지불조건·운송 조건·특약·납품장소는 복사한다. 오류: 404, 409 `DUPLICATE_DRAFT`(details 에 기존 초안 번호), 409 `NO_COPYABLE_ITEMS`, 409 `INACTIVE_REFERENCE`(비활성 업체). 응답은 작성과 같은 발주서 + `excluded` | 둘 다 |
| F6 | GET /purchase-orders/{id}/email-log | 메일 발송 시도 이력(#182): 종류(`ORDER`/`REMINDER`), 받는 주소, 보낸 사람 이름(`sent_by_name`, 이메일·번호 없음), 결과(`SENT`/`FAILED`/`UNSAVED`), 실패 코드, 링크 포함 여부, 시각. 최신순 20개씩. 다른 회사 404. 수정·삭제 API는 없다 | 둘 다 |
| F6 | POST /purchase-orders/{id}/supplier-reply | 직원이 전화·메일로 받은 공급업체 회신 기록(#265 PR4). 본문 `{"due_date": "YYYY-MM-DD"(선택), "reason": "받은 경로(필수, 500자 이하)"}`. ORDERED 만(부분 입고 포함), 상태는 그대로. 회신 횟수·5번 제한에 넣지 않는다. 이력 행위자 = 직원, 사유 = 받은 경로 | 둘 다 |
| 자동화 공급업체 확인 링크 | POST /supplier-reply/view, POST /supplier-reply/confirm | 로그인 없는 공개 경로(#265). 발주 메일 링크의 토큰(본문 `token`)으로 발주 내용 보기·확인 버튼(+회신 납기). 회사·발주 id 는 받지 않는다. `SUPPLIER_LINK_ENABLED=false` 면 404 | 공급업체(메일 링크) |
| F7 대시보드 | GET /dashboard | 부족·과잉·장기재고·진행 중 발주·이번 달 입출고 요약. 입고 예정과 월 입출고는 각각 `incoming_by_unit`, `in_by_unit`, `out_by_unit`에 재고 단위별 합계를 반환한다. | 둘 다 |
| 판매 분석 (#357) | GET /sales-analytics?days=7\|30\|90&bucket=day\|week | 기간 판매 추이(빈 날·주는 0), 품목별 판매 수량·비율·ABC(누적 80/95%), 현재고, 소진 예상일. 수량만(금액 없음). 판매 수량은 `net_sales_by`(SALE − 그 SALE 의 정정, 폐기·기타 출고 제외), 일평균·소진 예상일은 기간과 무관하게 추천과 같은 최근 30일 기준이고 `cover_status` 가 `INSUFFICIENT_DATA`(첫 이력 14일 미만)·`NO_SALES_30D` 면 숫자는 null. 소진 예상일 = `available_stock`(현재고 + `in_transit` 입고 예정, 추천과 같은 정의) ÷ 일평균. `cover_alert`(SHORT = 발주 추천 대상, OK, UNKNOWN = 품목·기본 공급업체 비활성이라 `lead_time_days` null 이거나 계산 제외)는 서버가 추천과 같은 함수로 판정. `trend` 구간마다 `days`(구간에 든 날 수, 7 미만이면 부분 주). 출처는 `source: SALE_MOVEMENTS`(판매 가져오기 + 직접 입력 SALE). 활성 품목 전부 + 기간 판매가 있는 비활성 품목, 판매량 많은 순 | 둘 다 |
| F8 발주 추천 | GET /recommendations | 현재 시점 추천 목록 계산·반환 | 둘 다 |
| 개선 제안 | GET /insights | 규칙 진단 목록(#435). 칸 `code, severity(HIGH/MEDIUM/LOW), target, observed, basis, action, link, product_id, supplier_id` 고정, 단가·금액·연락처 없음. 코드: STOCKOUT, SAFETY_LOW, DEMAND_UP, DEMAND_DOWN, LEADTIME_GAP, LATE_SUPPLIER, OVERSTOCK, MOQ_EXCESS. 저장·자동 변경 없음, 챗봇 도구 `insights`가 같은 결과를 쓴다 | 둘 다 |
| F8 | POST /recommendations/drafts | 선택한 품목으로 공급업체별 DRAFT 발주서 생성·품목 추가 | 둘 다 |

합계 엔드포인트는 41개다(점검용 `GET /health` 제외, 2026-11-09 라우터 기준, 판매 가져오기 3개 포함, 발주서 문서 2개·메일 발송 2개 포함). 발주 상태 변경을 PATCH의 status 칸으로 하지 않고 동사 경로(approve, order, cancel)로 나눴다. 이렇게 하면 "승인은 관리자만", "취소는 입고 없을 때만" 같은 규칙을 경로 하나에 하나씩 붙일 수 있고, 상태를 건너뛰는 요청(승인 생략)이 경로에서부터 존재하지 않는다(R5).

## 핵심 API 상세

업무 규칙이 가장 많이 들어가는 것만 자세히 적는다. 요청·응답의 칸 이름은 ERD의 칸 이름과 같다.

### 1) 출고 등록: POST /inventory-movements

```json
{
  "product_id": 12,
  "movement_type": "SALE",
  "quantity": 12,
  "sales_channel": "OWN_MALL",
  "movement_date": "2026-11-03"
}
```

요청의 quantity는 항상 1 이상 양수다. 늘고 줌(direction)은 서버가 movement\_type을 보고 정해 이력에 저장한다. 판매 채널은 movement\_type이 SALE일 때만 필수다(R7). 재고 조정은 같은 경로에 `"movement_type": "ADJUSTMENT"`, `"direction": "IN"` 또는 `"OUT"`, 필수 `"reason"`을 넣어 보낸다(R10). 조정은 재고 실사 차이 전용이고, 잘못 넣은 이력은 아래 2)의 정정으로 바로잡는다.

서버는 한 트랜잭션 안에서 ① 품목 줄을 잠그고 ② 현재고(이력 합계)를 읽고 ③ 빼고 난 값이 0 미만이면 저장하지 않고 오류를 돌려준다(R3). 재고 52개인 품목에 동시에 30개씩 두 건이 와도 한 건만 성공한다. 비활성 품목이어도 출고·조정과 발주 없는 직접 입고는 허용한다(남은 재고가 묶이지 않게, 반품처럼 발주 없이 돌아오는 물건도 받아야 한다).

```json
// 409 Conflict
{
  "error": {
    "code": "INSUFFICIENT_STOCK",
    "message": "현재고 52개보다 많이 출고할 수 없습니다.",
    "details": { "current_stock": 52, "requested": 60 }
  }
}
```

성공하면 201과 함께 등록된 이력과 등록 직후 재고(`stock_after`)를 돌려준다. 화면이 바로 재고 숫자를 갱신할 수 있다.

`movement_date`를 비우면 서울 기준 오늘로 저장한다. 미래 날짜와 오늘로부터 5년보다 이른 날짜(예: 2026-11-12이면 2021-11-12보다 이른 날짜, 0202-11-01 같은 오타)는 422 `VALIDATION_ERROR`, 그 사이의 과거 날짜는 허용한다(늦게 입력하는 경우, 하한은 #190). 발주 입고와 판매·입고 가져오기(`TOO_OLD_DATE` 문제 행)도 같은 공통 함수(`app/clock.py`의 `date_problem`)로 검사한다. 아직 일어나지 않은 입출고가 재고·30일 판매에 섞이지 않게 하기 위해서다(#29, 임시 확정). 이 경로는 `purchase_order_item_id`와 `CORRECTION`을 받지 않는다(422): 발주 입고는 3), 정정은 2)로만 한다.

### 2) 잘못 넣은 이력 정정: POST /inventory-movements/{id}/corrections

```json
{
  "quantity": 90,
  "reason": "판매 10개를 100개로 잘못 입력"
}
```

경로의 {id}가 바로잡을 원래 이력이다. 서버는 CORRECTION 이력 한 줄을 쌓는다. reverses\_movement\_id는 {id}, 품목은 원래 이력과 같고, direction은 원래 이력의 반대다. 원래 이력이 발주 입고면 purchase\_order\_item\_id도 원래 이력과 같은 값으로 넣는다. quantity와 reason은 필수다.

- 원래 이력이 없거나 다른 회사 이력이면 404 `NOT_FOUND`
- 원래 이력이 CORRECTION이면(정정의 정정) 422 `VALIDATION_ERROR`(임시 확정)
- 그 이력에 대한 정정 수량 합계가 원래 수량을 넘으면 409 `CORRECTION_EXCEEDS`
- 원래 이력이 발주 입고인데 발주가 ORDERED가 아니면 409 `INVALID_STATUS`. RECEIVED가 된 발주의 입고는 정정할 수 없다(한계)
- 정정 때문에 재고가 0 미만이 되면 409 `INSUFFICIENT_STOCK`. 출고 등록과 같이 품목 줄을 잠그고 검사한다(R3)
- 비활성 품목이어도 정정은 허용한다

예) 판매 100개(#51)를 잘못 넣고 정정 90개를 보내면, 재고는 −10만큼만 줄고 30일 판매 합계는 10이 된다(S13). 성공 응답은 출고 등록과 같다(201, 이력과 `stock_after`).

정정 이력의 `movement_date`는 원래 이력의 날짜를 따른다(날짜로 묶는 집계가 따로 챙기지 않아도 맞게, 고친 시각은 `created_at`). 실사 조정(ADJUSTMENT)도 정정할 수 있다. 발주 없는 직접 입고의 정정은 상태 검사 없이 재고 검사만 한다. 잠금 순서는 발주서 → 품목이다(발주 입고와 같은 순서로 교착 방지). 같은 원래 이력에 대한 동시 정정도 품목 줄 잠금으로 한 줄로 세워 합계가 원래 수량을 넘지 않는다(#30, 임시 확정).

### 2-1) 이력 조회: GET /inventory-movements

쿼리(모두 선택): `product_id`, `movement_type`, `date_from`, `date_to`, `sort`, 공통 `page`·`page_size`(기본 20, 최대 100).

- `movement_type`은 **여러 번** 보낼 수 있다. `movement_type=SALE&movement_type=DISPOSAL`이면 그 유형들 중 하나인 이력이 나온다(OR). 값이 하나면 예전과 같이 그 유형만. 같은 값을 두 번 보내도 한 번으로 센다. 값은 RECEIPT·SALE·DISPOSAL·OTHER\_OUT·ADJUSTMENT·CORRECTION 중 하나이고, 그 밖의 값은 하나만 섞여 있어도 422 `VALIDATION_ERROR`(예전에는 여러 번 보내면 오류 없이 마지막 값만 적용됐다)
- `sort`는 `date`(기본) 또는 `registered`. `date`는 입출고일 최신순(같은 날은 번호가 큰, 나중에 등록한 줄 먼저). `registered`는 등록 순서 최신순(`created_at`, 같은 시각이면 번호가 큰 줄 먼저)이라 **과거 날짜로 방금 등록한 줄도 맨 위**에 온다. 그 밖의 값은 422
- 기간은 양 끝 날짜를 포함하고, 시작일이 종료일보다 늦으면 422. 비활성 품목의 이력도 보인다. 우리 회사 이력만 나온다(다른 회사 번호로 걸러도 빈 목록)
- 응답은 `{"data": [...], "meta": {page, page_size, total}}`. 각 줄에 품목 `product_sku`·`product_name`, `purchase_order_item_id`(발주 입고면 값이 있다), 정정이면 `reverses_movement_id`가 들어 있다

예) 출고 등록 화면의 최근 출고 10건: `GET /inventory-movements?movement_type=SALE&movement_type=DISPOSAL&movement_type=OTHER_OUT&movement_type=ADJUSTMENT&sort=registered&page_size=10`

이력의 `product_unit`은 품목 재고 단위이고, `purchase_order_id`는 연결된 발주서가 있을 때만 값이 있다. `correctable_quantity`는 원본 수량에서 누적 정정을 뺀 값이며 정정 행은 null이다. `can_correct`는 지금 정정할 수 있는지(정정 행 아님 · `correctable_quantity` > 0 · 발주 입고면 발주가 ORDERED)이며 목록에서만 채우고 등록 응답에서는 null이다. `include_current_stock=true`를 주면 응답에 포함된 품목들의 `current_stock`을 함께 받는다.

발주서 응답(상세·목록·작성·수정·상태 변경·입고·추천 초안 공통)의 품목 줄 `items[]`에는 `product_sku`·`product_name`과 함께 품목 마스터의 현재 `unit`(예: "개")이 있다(#93).

### 박스 단위 발주 (#110, MVP 이후)

- 품목 등록·수정·조회에 선택 칸 `units_per_box`(박스 입수, 1~100만)와 `box_unit_cost`(박스당 구매 단가, 0~1억 원)를 추가한다. 두 값이 모두 있거나 모두 null이어야 한다. 설정한 뒤에는 하나만 수정할 수 있고, 둘 다 null을 보내면 해제한다.
- 수동 발주 작성·수정의 품목 줄은 기존 `{"product_id": 1, "quantity": 30, "unit_price": 1000}` 또는 박스 방식 `{"product_id": 1, "box_quantity": 3}`을 받는다. 두 방식은 한 발주서의 서로 다른 줄에서 함께 쓸 수 있다. 새 박스 줄은 품목의 박스 입수와 박스당 구매 단가를 복사한다. 기존 박스 줄은 DRAFT에서 박스 수를 고쳐도 당시 값으로 계산한다. 기존 화면이 그 줄을 재고 단위 방식으로 다시 보내면 수량이 당시 입수의 배수이고 `unit_price`가 그대로일 때만 반영한다.
- 발주 줄 응답의 `quantity`, `received_quantity`, `recommended_quantity`는 모두 재고 단위다. 박스 줄에는 발주 당시 `units_per_box`와 `box_unit_price`, 발주한 `box_quantity`를 담고, 재고 단위 줄에는 이 세 칸이 null이다. 모든 줄에 `line_total`(원)을 담는다. 박스 줄의 `unit_price`는 당시 품목의 재고 단위 구매 단가이고, 실제 발주 금액은 `box_quantity × box_unit_price`다. 재고 단위 줄의 금액은 `quantity × unit_price`다. 예를 들어 10개입 3박스, 박스당 10,005원은 `quantity: 30`, `line_total: 30015`다.
- 설정이 없는 품목에 박스 발주를 요청하거나, 박스 수를 환산한 재고 단위 수량이 기존 상한인 100만을 넘으면 422 `VALIDATION_ERROR`다.
- 발주단위 이름(#185): 품목 등록·수정에 선택 칸 `order_unit`(1~20자)을 받는다. 박스 설정이 있는데 비우면 "박스", 박스 설정 없이 보내면 422 `VALIDATION_ERROR`(field `order_unit`), 박스 설정을 해제하면 함께 비운다. 품목·추천·발주 줄 응답에 `order_unit`과 `unit_factor`(= `units_per_box`, 박스 설정이 없으면 기본단위·1)를 더한다. 발주 줄의 두 값은 발주 당시 스냅샷이다. 발주 요청의 품목 줄은 모르는 칸을 422로 거절하므로 `unit_factor`·`order_unit`을 보낼 수 없다.
- 최소 주문량(#194): 품목 등록·수정에 선택 칸 `min_order_units`(발주단위 수, 정수 1~1,000,000, null 이면 제한 없음)를 받고 품목 응답에 담는다. 발주 줄 응답의 `min_order_units`는 발주 당시 스냅샷이다. MOQ 미만 발주도 서버는 저장한다(화면이 확인을 받는다).

### 판매 가져오기 (#154, MVP 이후)

세 경로 모두 multipart로 `file`(.csv UTF-8·BOM·CP949, .xlsx 첫 시트, 5MB·5,000행 이하)을 매번 다시 받는다. 서버는 파일을 저장하지 않는다(무상태).

- `POST /sales-imports/inspect` (`file`, 선택 `status_col`): `headers`, `row_count`, `suggested`(머리글 이름으로 고른 열 번호 힌트), `status_values`(고른 상태 열의 값·개수, 50종 이하). 다른 열 값(수취인·주소 등)은 돌려주지 않는다.
- `POST /sales-imports/preview` (`file`, `options` JSON): 아무것도 쓰지 않는다. `options`는 `product_col`·`quantity_col`·`date_col`·`ref_col`(0부터, 서로 달라야 함), 선택 `status_col`+`statuses`, `option_col`, `sales_channel`, `exclude_problems`. 응답은 `apply_count`, `skipped`(사유별: `STATUS_NOT_SELECTED`·`ALREADY_IMPORTED`), `date_from`·`date_to`, `total_quantity`, `problem_count`, `problems`(앞 200건: `row` 파일 줄 번호, `reason`), `warnings`(한 SKU에 옵션 2종 이상).
- `POST /sales-imports` (201): 같은 입력 + `sales_channel` 필수. 품목을 번호순으로 잠근 뒤 다시 계산하고 `register_movement`로 SALE을 날짜순으로 쓴다(한 트랜잭션). 문제 행이 있고 `exclude_problems`가 아니면 409 `IMPORT_HAS_PROBLEMS`, 반영할 행이 없으면 409 `NOTHING_TO_IMPORT`, 동시에 같은 주문번호가 들어오면 409 `DUPLICATE_REF`.
- 문제 행 사유: `MISSING_SKU`, `INVALID_QUANTITY`(1~100만 정수), `INVALID_DATE`, `FUTURE_DATE`, `MISSING_REF`, `DUPLICATE_REF_IN_FILE`(뒤의 행만), `UNKNOWN_SKU`(다른 회사 SKU 포함), `INSUFFICIENT_STOCK`(품목마다 현재고에서 (날짜, 줄) 순으로 빼 음수가 되는 행. 문제 행은 재고를 쓰지 않은 것으로 친다).
- 파일 오류는 422 `FILE_TOO_LARGE`·`TOO_MANY_ROWS`·`INVALID_FILE`.

### 발주서 문서 (#157)

- `purchase_orders`에 선택 칸 `delivery_address`(납품장소), `payment_terms`(지불조건)가 생겼다(각 200자까지, 작성·수정·응답 공통). 작성할 때 `payment_terms`를 안 보내면 공급업체 기본값을 복사하고(추천 초안도 같다), 수정에서 `null`·빈 글자는 비운다.
- `GET /purchase-orders/{id}/document`: 화면과 엑셀이 같이 쓰는 값을 서버가 한 번 계산해 준다. `supplier`(수신처), `buyer`(발주처, 작성자 이름 포함), `lines`(No·품목명·SKU·단위·수량·단가·공급가액·비고), `currency`, `supply_total`·`vat`·`total`·`total_korean`, `due_date`·`delivery_address`(비면 회사 주소)·`payment_terms`·`memo`, `freight_terms`(운송조건 글자, 없으면 null)·`special_terms`(특약, 없으면 null). 외화 발주서(`currency` ≠ KRW, #267 PR 3)는 `lines[].unit_price`·`amount`·`supply_total`·`total` 이 통화 자릿수에 맞춘 글자(`"1250.50"`, JPY·VND 는 `"500"`)이고 `vat`·`total_korean` 은 null 이다(부가세 줄 없음, "(부가세 제외)" 표기, 외화 부가세 기준은 #268 보류). 환율·원화 환산·운송비 금액·부대비용·원가는 문서에 없다. 회사 정보가 비어 있어도 만들어진다(해당 칸은 null).
- 금액: 단가는 부가세 별도. 공급가액 합계의 10%를 원 미만 버림으로 한 번만 계산하고(줄별 세액 없음, 예: 1,005원 → 100원), 합계 = 공급가액 + 부가세. 박스 발주 줄은 단위 "박스", 수량은 박스 수, 단가는 박스 단가이고 비고에 `1박스=24개`를 적는다. 한글 금액은 `일금 팔십삼만육천 원정` 식이며 금액 문서 관례대로 1도 읽는다(`일천`, `일십만`).
- `GET /purchase-orders/{id}/document.xlsx`: 같은 값의 엑셀 한 장(수량·단가·금액은 숫자 칸). 두 경로 모두 DRAFT·CANCELLED는 409 `INVALID_STATUS`, 다른 회사·없는 번호는 404. 읽기만 하므로 GET이다. 화면의 PDF는 브라우저 인쇄로 저장하고, 서버 PDF(`fpdf2`, 나눔고딕 동봉)는 메일 첨부(#158)에만 쓴다.

### 메일 반자동 발송 (#158)

- `GET /purchase-orders/{id}/email`: `to`(공급업체 이메일, 없으면 null), `supplier_id`, `reply_to`(지금 사용자 이메일), `subject`(`[회사명] 발주서 PO-… (발주일자)`), `intro`(기본 앞머리), `fixed_html`(품목표·합계·발주 조건, 서버가 escape), `attachments`(PDF·엑셀 이름), `status`, `emailed_at`·`emailed_to`, `mail_ready`(SMTP 설정 여부). APPROVED·ORDERED만, 그 밖은 409 `INVALID_STATUS`.
- `POST /purchase-orders/{id}/email` 본문 `{"intro": "앞머리(1~2000자)", "resend": false}`. 받는 사람·제목·고정 본문은 서버가 만들고 본문으로 바꿀 수 없다(모르는 칸 422). 발주서 행을 잠근 뒤 검사 → SMTP 발송 → 성공이면 APPROVED는 ORDERED(+`ordered_at`), `emailed_at`·`emailed_to`·`emailed_by`를 덮어쓰고, 메일 발송 이력(`po_email_log`)에 SENT 1행을 넣어 함께 커밋한다. 응답은 발주서 하나.
- 이력(#182): 메일 서버 실패(502)는 발주서를 바꾸지 않고 FAILED 1행(실패 코드만)을 확정한다. 저장 실패(500 `MAIL_SENT_NOT_SAVED`)는 롤백 뒤 UNSAVED 1행을 한 번 남겨 본다. 409·503은 기록하지 않는다. 이력 저장이 실패해도 응답 코드는 원래대로이고, 서버 로그에는 발주서 번호만 남는다(주소·토큰 없음).
- 오류: ORDERED인데 `resend`가 없으면 409 `ALREADY_ORDERED`(더블클릭 두 번째 요청도 여기서 막힌다), 공급업체 이메일 없음 409 `NO_SUPPLIER_EMAIL`, SMTP 설정 없음 503 `MAIL_NOT_CONFIGURED`, 메일 서버 거부·연결 실패 502 `MAIL_FAILED`(상태는 APPROVED 그대로), 메일은 나갔는데 저장 실패 500 `MAIL_SENT_NOT_SAVED`(다시 보내지 말고 확인 후 "주문 완료 표시". 확인 링크를 넣어 보낸 경우에는 그 링크가 열리지 않으니 필요하면 '다시 보내기'를 누르라는 문장이 덧붙는다, #265). 다른 회사 404. 권한은 "주문 완료 표시"와 같이 관리자·담당자 둘 다.
- 보내는 주소는 시스템 주소 하나(`SMTP_FROM`, 표시 이름은 회사명), `Reply-To`는 보낸 사용자. SMTP 계정은 환경 변수(`SMTP_HOST`·`SMTP_PORT`·`SMTP_USER`·`SMTP_PASSWORD`·`SMTP_FROM`·`SMTP_SECURITY`)로만 받는다. 로컬 Docker는 가짜 메일함 mailpit(http://localhost:8025)으로 보낸다.

### 공급업체 확인 링크 (#265 PR2)

로그인 의존성이 없는 공개 경로다. 메일 링크 토큰이 인증이고, 토큰은 주소가 아니라 POST 본문으로 받는다(서버 접근 로그·Referer 에 남지 않게). 상태는 바꾸지 않는다(`state-machines.md` 2절).

- 독촉 메일(#269) `GET /purchase-orders/{id}/reminder`: 아무것도 바꾸지 않고 메일 서버에도 가지 않는다. 응답 `to`(없으면 null), `supplier_id`, `reply_to`, `subject`(`[회사명] 납기 확인 요청: 발주서 PO-… (납기 YYYY-MM-DD)`, 회신 납기가 있으면 그 날짜), `intro`(기본 앞머리), `fixed_html`(발주번호·발주일·약속 납기·회신 납기·남은 품목표·답장 안내, 링크가 켜져 있으면 링크 자리 문구), `with_link`, `mail_ready`, `sent_count`·`max_per_order`·`last_sent_at`·`next_allowed_at`, `blocked`(`REMINDER_LIMIT`/`REMINDER_TOO_SOON`/`REMINDER_DAILY_LIMIT`/null). 이메일 없음·메일 설정 없음·한도는 오류 대신 칸으로 알린다.
- 독촉 `POST /purchase-orders/{id}/reminder` 본문 `{"intro": "앞머리(1~2000자)"}`(모르는 칸 422). 첨부 없음. 응답은 보낸 뒤의 `sent_count`·`max_per_order`·`last_sent_at`·`next_allowed_at`. 검사 순서(발주서 행을 잠근 뒤): 다른 회사 404 → 스위치 503 `REMINDER_DISABLED` → 상태 409 `INVALID_STATUS`(ORDERED 만, details `{"status"}`) → 지연 409 `NOT_OVERDUE`(`receipt_due_condition("OVERDUE")`, 납기 없음이면 details `{"reason": "NO_DUE_DATE"}`, 아직 안 지났으면 `{"due_date", "supplier_due_date"}`, 남은 줄이 없으면 `{"reason": "NOTHING_REMAINING"}`) → 409 `NO_SUPPLIER_EMAIL` → 503 `MAIL_NOT_CONFIGURED` → 409 `REMINDER_LIMIT` `{"count", "limit"}` → 409 `REMINDER_TOO_SOON` `{"next_allowed_at"}` → 409 `REMINDER_DAILY_LIMIT` `{"limit"}` → 발송 실패 502 `MAIL_FAILED`(FAILED 1행) / 저장 실패 500 `MAIL_SENT_NOT_SAVED`(UNSAVED 1행). 404·409·503 은 기록하지 않는다.
- 단가 변동 경고 `POST /purchase-orders/price-check`(#283): 응답 `data`는 요청 줄마다 `{product_id, unit_price(보낸 값), alert}`이고 `alert`는 경고가 없으면 null, 있으면 `{direction(UP·DOWN·ZERO), percent, previous_unit_price(원), po_id, po_number, approved_on, message}`다(`message`는 서버가 만든 문장이라 화면은 그대로 보여 준다). 비교 대상은 같은 회사·같은 공급업체·같은 품목의 승인 이상(APPROVED·ORDERED·RECEIVED) 원화 발주 중 승인 시각이 가장 늦은 줄이다(같으면 발주서 번호가 큰 쪽). 수정 중인 DRAFT 자기 자신과 CANCELLED, 외화 발주는 빠진다. 직전이 박스 줄이면 박스 단가 ÷ 입수로 개당 환산해 비교한다. 입력이 비었거나(null) 직전이 없거나 직전이 0원이면 경고가 없고, 입력 0원은 직전이 있으면 `ZERO` 문장이다. 임계값은 `PRICE_ALERT_PERCENT`(기본 10, 오르내림 공통)이고 `|새−옛|×100 ≥ 임계×옛`(정확히 10%도 경고)을 분수로 판정하며 표시 퍼센트는 내림이다. 다른 회사 공급업체는 404, 다른 회사 품목은 찾지 못해 경고 없음이다. 발주서·문서·메일 응답에는 경고 칸이 없다(새 엔드포인트에만 나온다). 화면 연결은 후속 PR이다.
- 독촉 한도(설정값, 임시): `PO_REMINDER_INTERVAL_HOURS`(48), `PO_REMINDER_MAX_PER_ORDER`(3), `PO_REMINDER_DAILY_PER_COMPANY`(20, 서울 날짜 기준). 세는 행: `kind='REMINDER'` 이고 SENT·UNSAVED, 그리고 `failure_code='TIMEOUT'` 인 FAILED(시간 초과는 실제로 도착했을 수 있다). 회사 하루 상한은 회사 행을 잠그지 않아 동시에 보내면 조금 넘을 수 있다(느슨한 상한).
- 독촉 링크: `SUPPLIER_LINK_ENABLED` 가 켜져 있으면 발주서 메일과 같은 규칙으로 새 토큰을 발급한다(발송 성공 뒤 같은 트랜잭션에서만 저장, 옛 링크 무효, 본문에 "이전 메일의 링크는 더 이상 쓸 수 없으니 이 메일의 링크를 사용해 주세요"). 실패·저장 실패면 옛 링크가 그대로 유효하다. 공급업체 회신 횟수(5번)는 초기화되지 않는다.
- 링크 발급: 메일 발송(`POST /purchase-orders/{id}/email`)이 성공한 뒤에만 `secrets.token_urlsafe(32)` 토큰의 SHA-256 해시를 `purchase_orders.supplier_token_hash` 에, 만료(발송 시각 + 30일, DB 시각)를 `supplier_token_expires_at` 에 저장한다. 다시 보내면 새 토큰으로 덮어써 옛 링크는 무효. 발송이 실패하면 옛 토큰이 그대로 유효하다. 원본 토큰은 메일 본문에만 있다. 링크 형식은 `channels-and-deeplinks.md` B절.
- `POST /supplier-reply/view` 본문 `{"token": "…"}`: 발주 내용(허용 칸만, `supplier-document-fields.md` 5절). 아무것도 바꾸지 않는다.
- `POST /supplier-reply/confirm` 본문 `{"token": "…", "due_date": "YYYY-MM-DD"(선택)}`: 발주서 행을 잠근 뒤(FOR UPDATE) ORDERED 일 때만(부분 입고 포함) 처리한다. 판단 순서: ① 날짜 범위(서울 기준 오늘 ~ 1년 뒤, 밖이면 422 `VALIDATION_ERROR`, details `[{"field": "due_date", "reason": "out_of_range"}]`) → ② 토큰 → ③ 상태 → ④ 처음 확인이면 `supplier_confirmed_at` 기록 → ⑤ 날짜가 지금 회신 납기와 같으면 변화 없음(제한 검사 전) → ⑥ 날짜가 실제로 바뀔 때만 회신 5번 제한 → 갱신·`supplier_reply_count` +1. 날짜 없이 보내면 확인만(횟수 불변, 5번을 다 써도 성공). 이력은 `po_change_log` 에 `supplier_confirmed_at`(없음 → 시각)·`supplier_due_date`(이전 → 이후) 행, 행위자 NULL(화면 이름 "공급업체(메일 링크)"). 응답은 view 와 같은 모양.
- 두 경로 모두 요청 본문의 모르는 칸(예: `company_id`, `purchase_order_id`)은 422, 토큰은 1~100자. 응답 머리글 `Cache-Control: no-store`. 검증 오류 응답은 칸 이름·사유만 담고 입력값(토큰)을 되돌려 주지 않는다(`app/errors.py`).
- 직원 대신 입력은 로그인 경로 `POST /purchase-orders/{id}/supplier-reply`(위 표, #265 PR4)이고 같은 날짜 범위 함수(`supplier_reply.check_reply_date`)를 쓴다. 공개 응답의 허용 칸(`PUBLIC_KEYS`)은 그대로이고 직원이 적은 사유는 공개 응답에 나가지 않는다.
- 앱 안의 IP 기반 속도 제한은 없다(배포 플랫폼 몫, #43). 토큰은 32바이트 난수라 추측이 어렵고, 회신 변경은 5번으로 막는다. IP 는 저장하지 않는다.

### 안내 챗봇 (#199 PR2)

- `POST /chat/guide` 본문 `{"question": "1~500자(앞뒤 공백 제거)", "history": [{"question": "500자 이하", "sources": ["항목 ID, 5개 이하"]}]}`. `history`는 10개까지, 모르는 칸(예: 이전 답변 `answer`, `company_id`)이면 422. 이전 답변 글은 받지 않는다(조작된 대화 이력 방지). 질문 500자 + 이전 질문 10개면 약 6,000자라 LLM 입력 상한(`LLM_MAX_INPUT_CHARS` 20,000자)에 닿기 전에 여기서 막힌다. 안내서는 LLM 의 system 쪽 참고 문서(`ask(reference=)`)라 이 상한에 세지 않는다.
- 응답 `{"kind": "ANSWER"|"NOT_FOUND"|"DATA_QUESTION", "answer": 글, "sources": [{"id", "title", "path"}]}`. 근거 ID 는 서버가 안내서의 실제 항목 ID 와 대조해 없는 것은 버리고(최대 3개), ANSWER 인데 남은 근거가 없으면 NOT_FOUND 로 바꾼다. NOT_FOUND·DATA_QUESTION 의 `answer`는 서버의 고정 문장이다. 링크 `path`는 LLM 이 아니라 근거 항목의 "화면:" 줄로 만든다("준비 중" 항목은 null). 답 본문의 주소(http·www)는 지운다.
- LLM 에 보내는 것은 질문, 이전 질문, 실제 항목 ID 로 거른 이전 근거 ID 뿐이다. 회사 데이터는 보내지 않는다. 질문·답변 글은 DB·로그에 남기지 않는다(통계 표 `chat_daily_stats`에 숫자만, 로그는 `outcome`·`tokens_in`).
- 검사 순서와 오류: 스위치 `CHAT_GUIDE_ENABLED=false` → 503 `CHAT_DISABLED` / 같은 사용자의 1분 6번째 → 429 `CHAT_RATE_LIMITED`(`details.retry_after_seconds`, 서버 메모리) / 질문·이전 질문에 이메일·휴대전화·지역번호 전화(구분자 있을 때)·주민번호(하이픈 있을 때) 모양 → 422 `CHAT_PII_BLOCKED`(`details`에 위치·종류만, 원문 없음) / 회사 오늘 상한 → 429 `CHAT_DAILY_LIMIT`(`details.limit`) / LLM 실패 → 503 `LLM_UNAVAILABLE`(`details.reason`은 #180 그대로). 화면은 모두 안내 문장과 목차 링크로 처리한다.
- 챗봇 호출도 LLM 공통 한도(`LLM_DAILY_CALLS_PER_COMPANY`, 재시도 포함·월 예산)에 함께 센다. 챗봇 상한 100이면 재시도까지 최대 300번이므로 켤 때 공통 한도를 그 이상으로 올린다.
- `GET /chat/guide/toc` 응답 `{"enabled": 챗봇 스위치와 LLM 이 모두 켜졌는지, "items": [{"id", "title", "path", "target", "status"}]}`.

### 조회 도구 챗봇 후보 선택

- `POST /chat/tools`의 `NEED_INFO` 응답에 고를 후보가 있으면 `picks: [{"label": "표시할 후보 이름", "pick": "서명 토큰"}]`을 담는다. `candidates: string[]`는 기존대로 제공하며 `picks`의 순서와 같다. 대상은 입출고 이력의 품목, 발주서 목록·상태별 건수의 공급업체, 변경·메일 이력의 발주서다.
- `POST /chat/tools/pick` 본문은 `{"pick": "위에서 받은 서명 토큰"}`이고, 관리자·담당자 모두 쓸 수 있다. `TOOL` 응답은 일반 조회와 같은 `{kind, message, result, candidates}` 및 허용 열을 사용한다. 화면은 칩의 표시 글자를 질문이나 대화 이력에 붙이지 않고 토큰만 보낸다.
- 토큰은 `chat-tool-pick` 용도로 서명하며 로그인 사용자·회사에 묶인다. 발급 10분 후 만료되고 그전에는 다시 쓸 수 있다. 조회할 때 로그인 회사에서 후보를 다시 찾는다. 잘못되거나 만료된 토큰은 400 `CHAT_PICK_INVALID`, 후보를 로그인 회사에서 찾을 수 없으면 404 `NOT_FOUND`다. 본문 형식 오류는 422다.
- `CHAT_GUIDE_ENABLED`, `CHAT_TOOLS_ENABLED`, LLM 활성 설정은 일반 조회와 같다. 사용자 분당 한도 1칸을 쓰며, LLM 호출·회사 하루 상한·일별 통계 증가는 없다.

### 조회 도구 챗봇 with_guide

- `POST /chat/tools` 본문 `{"question", "history": [...], "with_guide": false}`. `with_guide`(참·거짓, 기본 false)가 없거나 false면 기본 응답 `{kind, message, result, candidates}`을 준다. 고를 후보가 있으면 `picks`도 담는다.
- `with_guide=true` 이고 도구 분류가 `GUIDE` 일 때만 같은 요청에서 안내 답(LLM 두 번째 호출, `/chat/guide` 와 같은 지시문·같은 서버 재검사)까지 준다: `{kind: "GUIDE", message, result: null, candidates: [], guide: {kind: ANSWER|NOT_FOUND|DATA_QUESTION, answer, sources: [{id, title, path}]}}`. `guide` 는 `/chat/guide` 응답과 같은 모양이고 `message` 는 `guide.answer` 와 같다. TOOL·NEED_INFO·UNSUPPORTED 는 `with_guide` 와 무관하게 그대로다(`guide` 칸 없음).
- 한도: 사용자 분당 한도 1칸, 회사 하루 상한 1칸, 통계 1칸(안내 결과에 해당하는 칸 하나: answered / not_found / data_question 중 하나. GUIDE → data_question 을 따로 올리지 않아 `requests = answered + not_found + data_question + failed` 가 유지된다). `tokens_in` 은 두 호출의 합.
- LLM 자체의 하루 호출 수(`LLM_DAILY_CALLS_PER_COMPANY`, `llm._reserve`)는 이 경우 요청 하나에 **2번** 줄어든다. 분당 한도·회사 상한과 따로 센다.
- 시간: 두 번째 호출은 `LLM_DEADLINE_SECONDS` 에서 첫 호출이 쓴 시간을 뺀 나머지만 쓴다(`llm.ask(deadline=)`). 남은 시간이 없거나 두 번째가 실패하면 질문을 버리지 않고 `{kind: "GUIDE", message: <고정 안내: 사용 안내 챗봇이나 사용 가이드 목차에서 확인>, guide: null}` 로 200 을 주고 `failed` 로 센다.
- 안내 LLM 에 보내는 것은 `/chat/guide` 와 같다: 질문과 이전 질문·알려진 근거 ID 뿐(#256).

### 웹 챗봇 발주 제안 상세

- `POST /chat/orders`는 기존 `message`와 함께 `excluded: [{n, label, reason_code}]`를 준다. `n`은 추천 목록 번호이며 목록 밖의 번호는 `label`이 `null`이다. `reason_code`는 `UNKNOWN_NUMBER`, `DUPLICATE`, `BAD_QUANTITY`, `NOT_DIVISIBLE`, `TOO_MANY`, `ALREADY_DRAFT`, `ALREADY_APPROVED` 중 하나다. 제외 항목이 없으면 빈 배열이다.
- `truncated`는 추천 전체에서 앞쪽 일부만 다룬 경우 `{total, shown}`이고, 전체를 다룬 경우 `null`이다. `shown`은 제안 후보로 다룬 수다. 제안 `lines`의 `warning`은 최소 주문량보다 적은 줄에만 붙는 경고 문장이다.

### 안내 챗봇 피드백 (#199 PR4)

- `POST /chat/guide/feedback` 본문 `{"helpful": true|false}`(엄격한 참·거짓, 모르는 칸이면 422: 질문 글·출처 ID·`company_id`는 받지 않는다). 관리자·담당자 모두. 응답 `{"recorded": true|false}`.
- 오늘(서울 날짜) 회사 행의 `helpful` 또는 `not_helpful`을 1 더한다. `helpful + not_helpful`이 그날 `answered`에 닿았으면(답이 없던 날 포함) 더하지 않고 200 `recorded: false`. 화면은 둘 다 "의견 고마워요"로 처리한다.
- 확인과 증가는 `UPDATE … SET helpful = helpful + 1 WHERE company_id = … AND day = … AND helpful + not_helpful < answered RETURNING id` 한 문장이라 동시 요청도 상한을 넘지 못한다. DB 제약(`ck_chat_daily_stats_feedback_le_answered`)이 한 번 더 막는다.
- `CHAT_GUIDE_ENABLED=false`면 503 `CHAT_DISABLED`. LLM 을 부르지 않아 LLM 스위치·한도와 무관하고 `requests`도 늘리지 않는다. 분당 한도는 따로 없다(그날 답한 수가 상한).
- 화면: ANSWER 답에만 버튼. 한 번 누르면 두 버튼이 꺼지고 취소·변경 없음. 실패 문장은 그 답 칸에만 보이고 패널 오류 줄을 건드리지 않는다.
- 한계: 누가 어느 답에 눌렀는지 저장하지 않아 같은 답에 여러 번 누르는 것(화면을 거치지 않은 직접 호출)은 막지 못한다. 그날 답한 수 안에서만 부풀릴 수 있다.

### 발주서 원가 (#267 PR 1)

- 작성·수정 본문에 `currency`(KRW·USD·EUR·JPY·CNY·VND), `exchange_rate`(기준 단위당 원, 0 초과 9,999.99 이하, 소수 둘째 자리까지), `freight_terms`(INCLUDED·BILLED·COLLECT·EXW·FOB·CIF·DDP), `freight_amount`(원, 0~1조, null = 미입력), `extra_costs`(`[{name(1~50자), amount(원)}]`, 최대 20줄), `special_terms`(1000자)가 생겼다. 작성에서 `currency`·`freight_terms`·`special_terms` 를 안 보내면 공급업체 기본값을 복사한다(보낸 null 은 비움). 수정에서 `currency` 는 null 불가, 통화를 바꾸면 `items` 도 함께 보내야 한다(422).
- 품목 줄: 원화 발주서는 지금처럼 `unit_price`(원), 외화 발주서는 `fx_price`(재고 단위 줄은 재고 단위당, 박스 줄은 발주단위당)만 받는다. 섞으면 422. 외화 단가는 통화 최소 단위까지(USD 0.035·JPY 0.5 는 422, 센트 미만 미지원), 0 이상 99,999,999.99 이하. 원화에 환율을 주면 422. 금액 칸은 JSON 숫자 또는 숫자 글자를 받고, 응답의 외화 금액·환율은 글자(`"1350.25"`)다.
- 응답: 발주서에 `currency`·`rate_unit`·`exchange_rate`·`krw_goods_total`(승인 때 고정)·`freight_terms`·`freight_amount`·`extra_costs`·`special_terms`, 그리고 서버가 계산한 `cost` 묶음 `{goods_fx_total, goods_krw, freight, extras_total, total, missing, received_goods_krw, received_total}`. `missing` 은 `exchange_rate`(외화인데 환율 없음)·`freight`(운송비 미입력). `received_*` 는 발주함·입고 완료에서 누적 입고 수량 기준(잔량 마감 수량 제외, 운송비·부대비용은 전액). 줄에는 `fx_unit_price`·`fx_box_unit_price`·`fx_line_total` 이 생겼고, 외화 줄은 `unit_price`·`line_total` 이 null 이다(줄에는 원화를 두지 않는다).
- 원가 칸은 내부 전용이다. 공급업체용 문서(`/document`·`document.xlsx`·PDF·메일)에는 통화·외화 금액·운송조건·특약만 나가고 나머지 원가 칸은 안 나간다(`supplier-document-fields.md`). `FX_ENABLED` 가 꺼져 있으면(기본) 외화 발주서의 문서·엑셀·메일은 409 `FX_DOCUMENT_NOT_READY`, 켜면 열린다(국내 먼저 배포).
- `FX_ENABLED` 가 꺼져 있으면(기본) 발주서 작성·수정(`PATCH`)에서 KRW 가 아닌 `currency`, `exchange_rate`, 줄의 `fx_price` 를 보내거나, 공급업체 등록·수정에서 KRW 가 아닌 `default_currency` 를 보내면 422 `FX_DISABLED`("해외 거래 기능은 아직 사용할 수 없습니다. 통화는 원화(KRW)만 선택할 수 있습니다.")다. 키를 보내지 않으면 통과하고, 이미 만든 외화 발주서·업체의 조회·승인·취소는 막지 않으며, 켜면 입력이 열린다.
- 공급업체 등록·수정·응답에 `default_currency`(기본 KRW, 수정에서 null 불가)·`default_freight_terms`·`default_special_terms`.
- 발주서 내보내기(`/purchase-orders/export`)에 통화·환율·운송비 조건·운송비·부대비용 합계·특약·품목 원화 합계·원가, 줄별 외화 단가·외화 발주단위 단가·외화 금액 열이 생겼다.

### 매입 세금계산서 (#268)

내부 전용이다. 발주서 응답·문서·엑셀·메일·공개 확인 화면에는 넣지 않고 아래 경로로만 읽는다. 권한은 관리자·담당자 둘 다, 다른 회사 발주서는 모두 404. 원화 발주서만(외화 부가세 기준 보류).

- `GET /purchase-orders/{id}/tax-invoices` → `{can_record, items, summary}`. `can_record` 는 지금 새 계산서를 기록할 수 있는지(발주함·입고 완료이고 원화)를 서버가 계산한 값이고, 화면은 발주 상태로 직접 판단하지 않고 이것만 따른다. `items` 는 최신순(취소한 것 포함) `{id, invoice_number, issue_date, supply_amount, tax_amount, total, tax_expected, memo, created_by, created_by_name, created_at, cancelled_at, cancelled_by, cancelled_by_name, cancel_reason}`. `total` = 공급가액 + 세액, `tax_expected` = 공급가액 × 10% 원 미만 버림(발주서 문서의 `vat_of`, 다르면 화면이 안내만). `summary` = `{received_goods_krw, supply_total, tax_total, difference, status, line_count}`: 합계는 취소 제외, `difference` = `supply_total − received_goods_krw`(+ 더 받음, − 덜 받음), `status` = `PENDING`(입고 금액 0, 취소하지 않은 계산서 0장: "입고 후 대조됩니다") / `MISSING`(입고 금액 > 0, 계산서 0장) / `MATCHED`(차이 0) / `DIFFERENT`(그 외, 입고 0인데 계산서가 있는 경우 포함), `line_count` = 입고된 줄 수. 입고 금액은 원가의 `cost.received_goods_krw` 와 같은 값(정정 반영, 잔량 마감 제외, 발주함·입고 완료가 아니면 0).
- `POST /purchase-orders/{id}/tax-invoices` (201) 본문 `{invoice_number(1~50자, 앞뒤 공백 제거), issue_date, supply_amount, tax_amount(0~1조 정수), memo?}`. 모르는 칸(`supplier_id` 등) 422. 발주서 행을 잠근 뒤 검사 순서: 404 → 상태 409 `INVALID_STATUS`(ORDERED·RECEIVED 만, details `{"status"}`) → 외화 422 `VALIDATION_ERROR`(field `currency`) → 발행일 422(field `issue_date`, 미래·5년보다 이름) → 번호 409 `DUPLICATE_TAX_INVOICE`(같은 회사·같은 공급업체의 취소하지 않은 같은 번호, 동시 요청도 DB 유일 인덱스로). 응답은 GET 과 같은 모양(`can_record` 포함).
- `POST /purchase-orders/{id}/tax-invoices/{invoice_id}/cancel` 본문 `{reason}`(필수, 500자, 공백뿐이면 422). 발주서 상태와 관계없이 된다(취소된 발주 포함). 다른 발주서의 계산서 id 는 404, 이미 취소면 409 `ALREADY_CANCELLED`. 행은 지우지 않는다. 응답은 GET 과 같은 모양.
- 목록 필터 `GET /purchase-orders?tax_invoice=missing`: 입고 기록(RECEIPT)이 있고 취소하지 않은 계산서가 0장인 발주서. `GET /purchase-orders/status-counts` 도 같은 `tax_invoice` 를 받아 같은 조건(`filtered_orders`)으로 센다. 그 밖의 값은 422. 내보내기에는 아직 없다.

### 회사 정보 (#156)

- `GET /company`: `id`·`name`·`business_number`·`representative`·`address`·`phone`(비어 있으면 null). `PATCH /company`: 보낸 칸만 바꾸고, `null`·빈 글자는 비운다(관리자만, 담당자 403). 회사명·`id`·`company_id`는 받지 않는다(무시).
- `business_number`는 `123-45-67890` 또는 `1234567890`을 받아 숫자 10자리로 저장한다. 그 밖(자리 수·하이픈 위치·글자)은 422 `VALIDATION_ERROR`.
- 공급업체에 선택 칸 `payment_terms`(200자까지, 지불조건 기본값)가 생겼다. 등록·수정·응답 공통.

### 품목·입고 가져오기 (#155)

파일 규칙과 세 단계는 판매 가져오기와 같다.

- `POST /receipt-imports/inspect` (`file`): `headers`, `row_count`, `suggested`.
- `POST /receipt-imports/preview` (`file`, `options` JSON): `options`는 `product_col`(필수), 선택 `quantity_col`(없으면 품목만 등록)·`date_col`(수량 열이 있으면 필수)·`ref_col`(없으면 `날짜|SKU|수량|n번째`로 번호를 만든다), 새 품목용 `name_col`·`unit_col`·`cost_col`·`safety_col`(비면 0), `supplier_col`(섞임 확인용), `default_supplier_id`, `exclude_problems`. 열은 서로 달라야 한다. 응답은 `new_product_count`·`new_products`(앞 200개), `apply_count`, `skipped`(`ALREADY_IMPORTED`·`PRODUCT_EXISTS`·`SAME_SKU_ABOVE`), `date_from`·`date_to`, `total_quantity`, `problem_count`, `problems`, `warnings`(새로 넣을 입고와 같은 날·같은 SKU의 RECEIPT가 이미 있으면 `sku`·`date`·`existing_quantity`. 막지 않고 알린다). `default_supplier_id`가 다른 회사면 404, 비활성이면 409. `supplier_col`을 골랐고 새 품목 행의 업체 값(빈 칸 제외)이 2곳 이상이면 422 `MULTIPLE_SUPPLIERS`(반영도 같음).
- `POST /receipt-imports` (201): 품목을 번호순으로 잠근 뒤 다시 계산하고, 새 품목을 만든 다음 RECEIPT를 날짜순으로 쓴다(한 트랜잭션). 새 품목이 있는데 공급업체가 없으면 422, 문제 행이 있으면 409 `IMPORT_HAS_PROBLEMS`, 할 일이 없으면 409 `NOTHING_TO_IMPORT`, 같은 SKU·번호가 동시에 들어오면 409 `IMPORT_CONFLICT`.
- `POST /product-imports/inspect|preview` + `POST /product-imports` (#189): 같은 틀(파일은 저장하지 않고 매번 다시 받음). `options`는 필수 열 `product_col`·`name_col`·`unit_col`·`cost_col`, 선택 열 `safety_col`·`order_unit_col`·`factor_col`(환산계수)·`box_cost_col`(발주단위 단가)·`moq_col`·`color_col`·`size_col`·`spec_col`·`group_col`, `default_supplier_id`(새 품목이 있을 때 반영에 필수), `exclude_problems`, 선택 `expected_new_count`·`expected_update_count`. SKU(공백 제거·대문자)로 우리 회사 품목과 맞춰 있으면 수정, 없으면 신규. 빈 칸은 "변경 없음"(비우는 기능 없음), 기존 품목의 `is_active`·기본 공급업체는 그대로. 신규는 품목명·기본단위·구매단가 필수. 환산계수·발주단위 단가는 기존 값과 합쳐 함께 있어야 하고 발주단위 이름은 환산계수가 있을 때만(어기면 `BOX_SETTINGS_INCOMPLETE`). 미리보기 응답: `new_count`·`update_count`·`unchanged_count`, `new_products`·`updates`(칸별 이전→새 값, 각 앞 200개), `problem_count`·`problems`. 반영 응답: `created_count`·`updated_count`·`unchanged_count`·`problem_count`·`preview_changed`·`message`(그 사이 다른 사용자가 같은 SKU를 먼저 등록하면 신규가 수정으로 바뀌고, `expected_*`와 건수가 다르면 `preview_changed: true`). 문제 사유: `MISSING_SKU`·`DUPLICATE_SKU_IN_FILE`·`INVALID_VALUE`(틀린 칸 이름을 문장에 담음)·`MISSING_REQUIRED`·`BOX_SETTINGS_INCOMPLETE`·`DUPLICATE_OPTION`(같은 그룹에 색상·사이즈·규격이 같은 활성 품목, 파일 안 또는 등록된 품목. 옵션을 바꾸지 않는 기존 겹침은 막지 않음). 오류는 `IMPORT_HAS_PROBLEMS`·`NOTHING_TO_IMPORT`·`IMPORT_CONFLICT`(409), 공급업체 없음 422.
- `POST /{sales|receipt|product}-imports/suggest` (`file`, #193): LLM 열 매핑 제안(읽기만, 저장·자동 반영 없음). 항상 200이고 `source`·`reason`·`mapping`(inspect의 `suggested`와 같은 칸→열 번호)·`confidence`(칸→`high`|`low`)·`samples`(짝지어진 칸만, 앞쪽 값 5개·30자)를 준다. `source`는 `template`(템플릿과 머리글이 같아 LLM을 부르지 않음, 품목·판매만), `llm`(검증 통과), `rules`(그 밖: `mapping`·`confidence`·`samples`는 null, 화면은 inspect의 `suggested`로 기존 열 지정). `reason`은 코드 값만: #180 래퍼의 `DISABLED`·`DAILY_LIMIT`·`BUDGET`·`TIMEOUT`·`UPSTREAM`·`BAD_OUTPUT`·`TOO_LARGE`, 또는 `TOO_MANY_COLUMNS`(60열 초과, LLM 안 부름)·`INVALID_MAPPING`(없는 열·중복·필수 칸 누락·각 가져오기의 열 규칙 위반이면 답 전체를 버림). LLM에는 머리글(제어문자 제거·40자, 숫자가 절반 이상이면 모양으로)과 열마다 앞쪽 5행의 값 모양 최대 3개(숫자→9, 한글→가, 영문→A/a, 그 밖→?, 20자)만 보낸다. 실제 값·회사 번호·파일 이름은 보내지 않는다. 파일을 읽을 수 없으면 inspect와 같은 422.
- 문제 행 사유: `MISSING_SKU`(비었거나 50자 초과), `INVALID_QUANTITY`, `INVALID_DATE`, `FUTURE_DATE`, `MISSING_REF`, `DUPLICATE_REF_IN_FILE`, `INVALID_PRODUCT_INFO`(새 SKU의 첫 행 값이 품목 등록 규칙에 어긋남, 그 SKU의 모든 행).

### 재고 실사 일괄 조정 (#420)

- `GET /stock-counts/sheet?format=xlsx|csv`: 우리 회사 모든 품목(비활성 포함)을 SKU 순으로 `SKU·품목명·옵션(색/사이즈/규격)·단위·시스템 재고·실제 수량(빈칸)`. 내보내기(#191)와 같은 수식 주입 방어·50,000행 상한.
- `POST /stock-counts/preview` (`file`): 머리글 `SKU`·`실제 수량`으로 열을 찾는다(없으면 422). 실제 수량 빈칸은 세지 않음(`not_counted_count`, 0 으로 보지 않음). 응답: `counted_count`·`unchanged_count`·`increase_count`/`increase_total`·`decrease_count`/`decrease_total`·`net_total`, `changes`(차이 있는 품목, 앞 200개, `sku·name·option·unit·system_stock·actual·diff·sheet_changed`), `sheet_changed`(파일의 시스템 재고 ≠ 지금 재고, 알림만), `problems`(`MISSING_SKU`·`INVALID_QUANTITY`(음수·소수·글자)·`DUPLICATE_SKU`(그 SKU 모든 행)·`UNKNOWN_SKU`(다른 회사 SKU 포함)), `snapshot`(센 품목의 (id, 재고) 지문).
- `POST /stock-counts` (201, `file` + `options` JSON `{reason(필수), expected_snapshot(필수), exclude_problems}`): 파일 품목을 번호순으로 잠그고 다시 계산한다. 지문이 다르면 409 `PREVIEW_CHANGED`(아무것도 쓰지 않음, 같은 파일 이중 반영도 여기서 막힌다), 문제 행 409 `IMPORT_HAS_PROBLEMS`, 차이 없음 409 `NOTHING_TO_IMPORT`, 사유 없음 422. 차이 있는 품목만 오늘 날짜 ADJUSTMENT(품목당 한 줄, IN/OUT)로 `register_movements` 한 번에 쓴다.

### 목록 내보내기 (#191)

모두 GET, 필수 쿼리 `format=csv|xlsx`(그 밖은 422). 쪽 정보(`page`·`page_size`)는 없고 조건에 맞는 모든 행을 내보낸다. 관리자·담당자 둘 다 쓴다. 한 번에 50,000행까지이고 넘으면 422 `EXPORT_TOO_LARGE`("기간이나 조건을 좁혀 주세요"). 화면은 현재 목록의 검색·필터 쿼리를 그대로 붙인다.

- `GET /products/export`: `include_inactive`·`q`·`default_supplier_id`·`group_code` (품목 목록과 같은 조건). 가져오기(#189)에 다시 올릴 수 있는 열.
- `GET /stock/export`: `include_inactive`·`status`·`q`·`group_code` (재고 현황과 같은 조건).
- `GET /inventory-movements/export`: `product_id`·`movement_type`(여러 번 가능)·`date_from`·`date_to`·`sort`. 시작일이 종료일보다 늦으면 422.
- `GET /purchase-orders/export`: `supplier_id`·`status`·`q`·`receipt_due`. 파일은 발주서 항목 줄 단위.

### 품목별 재고 추이 (#126)

`GET /stock/{product_id}/trend`는 품목 정보와 서울 기준 오늘을 포함한 30일의 `days`를 날짜 오름차순으로 반환한다. `closing_stock`은 기간 전 재고에 날짜별 입출고·조정·정정을 반영한 수량이다. 이력이 시작되기 전에는 null이며, 이후 변동 없는 날은 전날 값을 이어 간다. 오늘 값은 조회 시점까지의 수량이다.

`received_quantity`는 해당 날짜 입고에서 입고 정정을 뺀 수량이고, `reached_zero`는 직전 마감이 양수이고 해당 날짜의 마감 재고가 0일 때 true다. 정정은 원래 이력 날짜에 반영한다. 다른 회사 품목은 404다.

### 입고 납기 요약과 목록 필터 (#120)

대시보드 입고 대기 카드의 `purchase_orders.due_today`와 `purchase_orders.overdue`는 서울 기준으로 오늘이 납기인 발주함(ORDERED) 건수와 오늘보다 납기가 이른 발주함 건수다(#120). 부분 입고 발주도 한 건으로 센다.

발주 목록 `GET /purchase-orders?receipt_due=`에는 `TODAY`(오늘), `OVERDUE`(오늘보다 이전), `NEXT_7_DAYS`(내일~7일 뒤, 양 끝 포함), `UNSCHEDULED`(납기 미정)를 지정할 수 있다. 회사, 공급업체, 상태, 발주번호 검색 조건과 함께 발주함(ORDERED)인 줄을 먼저 거른 뒤 최신순으로 쪽을 나눈다. 발주함 이외의 상태를 함께 지정하면 빈 목록이고, 알 수 없는 납기 구간은 422다.

#### 입력 확인 경고와 멱등 키 (#190)

저장 전에 사용자 확인이 필요한 입력은 409 `CONFIRM_REQUIRED`로 돌려주고 아무것도 저장하지 않는다. 같은 본문에 `"confirm_warnings": true`를 넣어 다시 보내면 처리한다. 막는 것이 아니라 확인을 받는 것이다.

- `LARGE_QUANTITY`: 수량(재고 단위)이 최근 30일 순판매(SALE − 판매 정정, 추천과 같은 숫자) × 3을 넘는다. 예) 30일 판매 300 → 900까지 통과, 901부터 경고. 30일 판매가 0인 품목과 정정은 검사하지 않는다. 직접 입고·출고·조정과 발주 입고(줄마다)에 적용한다(배수 3은 임시값).
- `INACTIVE_PRODUCT`: 비활성 품목의 직접 입고·출고·조정. 이미 ORDERED인 발주의 입고에는 내지 않는다(데이터 원칙 8).

```json
// 409 Conflict
{"error": {"code": "CONFIRM_REQUIRED", "message": "확인이 필요합니다. SOLD: 수량 301개가 최근 30일 판매(100개)의 3배를 넘습니다. 맞으면 확인 후 다시 보내 주세요.",
  "details": {"warnings": [{"code": "LARGE_QUANTITY", "product_id": 3, "sku": "SOLD", "quantity": 301, "sales_30d": 100, "limit": 300}]}}}
```

직접 입출고·정정·발주 입고 POST는 선택 헤더 `Idempotency-Key`(1~100자, 화면이 요청마다 새로 만든다)를 받는다. 같은 회사·경로·키로 다시 오면 새로 저장하지 않고 첫 응답을 상태 코드까지 그대로 돌려준다(24시간 유지). 같은 키에 다른 내용은 422 `IDEMPOTENCY_KEY_REUSED`. 지문에서 `confirm_warnings`는 빼므로 "409 → 확인 후 같은 키로 재전송"은 같은 요청이다. 실패한 요청(4xx·5xx)은 키를 남기지 않는다. 헤더가 없으면 이전과 같다. 동시에 같은 키가 오면 두 번째는 첫 요청이 끝날 때까지 기다린 뒤 첫 응답을 받는다(잠금 순서: 키 → 회사 → 발주서 → 품목, 키 테이블은 erd.md). 발주서 작성(`POST /purchase-orders`)은 대상이 아니다. 화면(`app/lib/confirmed-post.ts`)은 보낼 본문(키 순서 고정, `confirm_warnings` 제외)이 직전과 같으면 같은 키, 다르면 새 `crypto.randomUUID()`, 성공하면 키를 버리고, 409면 경고를 `window.confirm` 문장으로 보여 확인 시 같은 키로 다시 보낸다(취소하면 보내지 않고 입력 유지).

### 관리자 로그인 메일 인증코드 화면 흐름 (#179)

- 로그인 응답에 `otp_required: true`(+ `code_sent, message, expires_in, resend_after`)가 오면 화면은 로그인 화면 안에서 코드 입력 단계로 바꾼다. 이 응답이 없으면(직원, 유예 중 관리자) 기존처럼 바로 대시보드다.
- 코드 확인·재발송 요청은 401이어도 로그인 화면으로 새로고침하지 않고(`redirectOn401: false`) 서버 문장을 그대로 보여 준다. 틀린 코드(`OTP_INVALID`)·만료(`OTP_EXPIRED`)는 코드 단계에 머물고, `OTP_RESTART`·`UNAUTHENTICATED`·`TOO_MANY_ATTEMPTS`는 비밀번호 단계로 돌아간다.
- 재발송 카운트다운은 `resend_after`(또는 `OTP_RESEND_WAIT`의 `details.retry_after`)로 마감 시각을 정해 현재 시각과의 차이로 계산한다. 코드 단계는 화면 상태일 뿐이라 새로고침하면 처음 단계로 돌아간다(60초 안에 다시 로그인하면 서버가 새 메일 없이 기존 코드를 살려 준다).
- 유예 중 관리자는 로그인 응답의 `otp_notice`를 받는다. 화면은 이 날짜 문장만 sessionStorage에 남겨 레이아웃 상단 배너로 보여 주고, 닫으면 지운다(코드·토큰·이메일은 저장하지 않는다).

### 3) 발주 입고: POST /purchase-orders/{id}/receipts

```json
{
  "movement_date": "2026-11-10",
  "items": [
    { "purchase_order_item_id": 301, "quantity": 40 }
  ]
}
```

한 트랜잭션에서 품목별 입고 이력(RECEIPT)을 쌓고, 누적 입고량을 계산해 발주 상태를 정한다. 부분 입고면 ORDERED 유지, 모든 품목이 다 찬 뒤에만 RECEIVED다. 누적 입고량이 발주 수량을 넘으면 409 `OVER_RECEIPT`, 상태가 ORDERED가 아니면 409 `INVALID_STATUS`로 막는다. 누적 입고량은 연결된 RECEIPT 합계에서 연결된 CORRECTION 합계를 뺀 값이다. 품목이나 공급업체가 비활성이 되었어도 이미 ORDERED인 발주의 입고는 허용한다. 응답에는 갱신된 발주 상태와 품목별 누적 입고량을 담는다.

박스 발주 줄은 입고 요청에서 `quantity` 대신 `box_quantity`를 보낼 수 있다(#110). 예를 들어 `{"purchase_order_item_id": 1, "box_quantity": 2}`는 발주 당시 입수가 10이면 재고 단위 20개로 검사·저장한다. 초과 입고 오류의 `requested`·`remaining`도 재고 단위다. 낱개 입고는 기존 `quantity`를 쓰고 입고 정정도 재고 단위로 요청한다. 박스 입수가 없는 발주 줄에 `box_quantity`를 보내면 422다.

행 잠금 순서는 회사 → 발주서 → 품목이고, 여러 품목은 품목 번호 순으로 잠근다(교착 방지, PROGRESS.md의 행 잠금 순서).

입고일(`movement_date`)은 비우면 서울 오늘, 미래 날짜는 422(직접 입고와 같은 규칙). 한 요청의 모든 줄을 먼저 검사해 하나라도 넘치면 아무것도 저장하지 않는다(초과 메시지에 남은 수량, details에 `remaining`). 같은 줄을 두 번 보내면 422, 이 발주서에 없는 줄은 404. RECEIVED가 되면 `received_at`은 이 발주서 입고 이력 중 가장 늦은 입고일이다(erd.md). 응답은 201과 갱신된 발주서(`GET /purchase-orders/{id}`와 같은 모양)다(#35).

### 4) 발주 상태 변경: approve · order · cancel

세 경로 모두 요청 본문이 없다. 서버가 현재 상태를 보고 허용되는 한 단계만 바꾼다(DRAFT→APPROVED→ORDERED). 그 밖의 요청은 409 `INVALID_STATUS`, 담당자가 approve를 부르면 403 `FORBIDDEN_ROLE`(S11), 입고 이력이 있는 발주의 cancel은 409 `CANNOT_CANCEL_RECEIVED`이다(입고 후 전부 정정해 누적 입고량이 0이어도 RECEIPT 기록이 있으면 마찬가지, 임시 확정). 비활성 공급업체나 비활성 품목이 든 DRAFT를 approve하면 409 `INACTIVE_REFERENCE`이다. 상태 변경은 모두 한 번에 하나씩만 되도록, 서버가 먼저 발주서 행을 잠그고(SELECT … FOR UPDATE) 그 **뒤에** 현재 상태를 읽어 검사한 다음 바꾼다(두 명이 동시에 눌러도 한 번만 반영. 잠그기 전에 읽은 상태로 검사하면 두 요청이 모두 DRAFT를 보고 통과할 수 있다). "갱신 구문에 상태 조건을 넣는 방식"(UPDATE … WHERE status = …)은 쓰지 않는다. 입고·정정과 같은 행 잠금 방식으로 맞춰 잠금 순서 규칙 하나로 관리한다(#34, #71).

상태 변경이 다른 행을 함께 잠가야 하면 회사 → 발주서 → 품목 순서를 지킨다(PROGRESS.md의 행 잠금 순서).

허용 이동 표(#34). 여기 없는 이동은 모두 409 `INVALID_STATUS`다. RECEIVED는 입고(3))가 모든 품목이 다 찬 뒤에 정한다.

| 경로 | 출발 상태 | 도착 상태 | 역할 | 추가 검사 | 남기는 칸 |
| --- | --- | --- | --- | --- | --- |
| approve | DRAFT | APPROVED | 관리자 | 비활성 업체·품목이 들면 409 `INACTIVE_REFERENCE`, 외화인데 환율이 없으면 422 `VALIDATION_ERROR`(#267) | approved\_by, approved\_at, krw\_goods\_total |
| order | APPROVED | ORDERED | 둘 다 | 없음 | ordered\_at |
| cancel | DRAFT, APPROVED, ORDERED | CANCELLED | 둘 다 | 연결된 RECEIPT 행이 있으면 409 `CANNOT_CANCEL_RECEIVED` | cancelled\_at |

동시에 눌러도 한 번만 반영되는 방법은 위에 적은 발주서 행 잠금이다(동시 승인 8건 → 1건 성공, 테스트로 확인). 응답은 바뀐 발주서(`GET /purchase-orders/{id}`와 같은 모양)다.

### 5) 발주 추천 조회: GET /recommendations

계산은 이 요청이 올 때 서버가 한다(계산 결과를 저장하지 않는다. 임시 확정, ERD와 같다). 예시는 일평균 10, 리드타임 5, 안전재고 20, 현재고 50인 품목(S1)이다.

```json
{
  "data": {
    "items": [{
      "product_id": 12, "product_sku": "WT-10", "product_name": "물티슈 10롤", "supplier_id": 3, "supplier_name": "한빛유통",
      "current_stock": 50, "in_transit": 0, "available": 50,
      "avg_daily_sales": 10, "lead_time_days": 5, "safety_stock": 20,
      "reorder_point": 70, "recommended_quantity": 160,
      "reason": "최근 30일 하루 평균 10개가 팔렸고 리드타임은 5일입니다. 리드타임 동안 50개가 필요하고 안전재고 20개를 더하면 70개입니다. 지금 가용재고는 50개라서 발주를 추천합니다. 추천 수량은 160개입니다."
    }],
    "excluded": [
      { "product_id": 15, "product_sku": "TW-5", "product_name": "수건 5입", "code": "NO_SALES_30D", "message": "최근 30일 판매 없음" }
    ]
  }
}
```

`items`는 추천 대상(가용재고 ≤ 재주문점)만 최신 품목 먼저 담고, 충분한 품목은 어느 목록에도 넣지 않는다. 쪽 나누기는 하지 않는다(2026-11-04 사용자 결정, 모든 품목을 계산한 뒤 골라내므로). `avg_daily_sales`·`reorder_point`는 float다. `excluded`에는 추천을 계산할 수 없는 품목과 이유 코드를 담는다: `MISSING_INFO`(S7, 기본 공급업체가 비활성, 메시지 "기본 공급업체가 비활성입니다. 품목 정보를 확인하세요"), `INSUFFICIENT_DATA`(S6, (오늘 − 첫 입출고 날짜) < 14일), `NO_SALES_30D`(S5). 여러 사유가 겹치면 MISSING\_INFO → INSUFFICIENT\_DATA → NO\_SALES\_30D 순서로 첫 번째 하나만 낸다(S14). 비활성 품목은 추천 목록에 나오지 않는다.

`avg_daily_sales`와 `reorder_point`는 소수 그대로 계산하고, `recommended_quantity`만 올림한 정수다. 예) 30일 판매 7, 리드타임 5, 안전재고 2, 가용재고 0 → 일평균 0.233…, 재주문점 3.17, 추천 수량 6.43 → 7(S12). 화면과 이유 문구에서는 일평균을 소수 첫째 자리까지 보여준다. 이유 문구는 AX 설계 문서의 문장 틀에 계산 숫자만 끼워 넣는다(확정, LLM은 C1).

박스 설정 품목의 추천에는 현재 `units_per_box`, `box_unit_cost`, `recommended_box_quantity`를 함께 반환한다(#110). 27개를 10개입으로 발주할 때 `recommended_quantity`는 27이고 `recommended_box_quantity`는 3이다. 박스 설정이 없는 품목은 추가 세 칸이 null이다. 모든 추천에는 `recommended_order_units`(발주단위 수, 27개 ÷ 10 → 3)와 `recommended_arrival_quantity`(도착 수량, 3 × 10 = 30)도 함께 반환한다(#187). 박스 설정이 없으면 환산계수 1이라 두 칸 모두 `recommended_quantity`와 같다.

최소 주문량(#194): `recommended_order_units` = max(발주단위 올림, `min_order_units`)이다. 추천 응답에 `min_order_units`와 `moq_applied`(최소 주문량 때문에 발주단위 수가 늘어났으면 true)를 더한다. 늘어난 경우 이유 문구 끝에 "최소 주문량 5BOX를 적용해 5BOX(500개)를 추천합니다. 부족분보다 340개 많습니다." 문장이 붙는다. `recommended_quantity`는 그대로 부족 수량이다. 수량을 비운 초안 만들기도 같은 값을 쓴다.

작성 중 발주서(#184): 추천 응답의 각 항목에 `draft`(그 품목이 든 DRAFT 발주서, 없으면 null)가 붙는다. 칸은 `purchase_order_id`, `po_number`, `quantity`, `box_quantity`(발주 당시 입수로 환산, 박스 줄이 아니면 null), `order_unit`, `units_per_box`(발주 당시 값). 화면이 DRAFT 목록(최대 100장)을 따로 읽던 방식을 대신한다. 쿼리는 1번 늘고 품목 수와 무관하며 회사 조건을 줄·발주서 양쪽에 건다. 같은 품목이 초안 두 장에 있으면 번호가 작은 초안이다. 발주서 한 장의 품목 줄은 작성·수정·추천 초안 모두 최대 2,000줄이다(초과 422 `VALIDATION_ERROR`). 추천 초안이 기존 DRAFT에 줄을 더하면 합친 뒤 총 줄 수도 2,000을 넘을 수 없다(422, 아무것도 바뀌지 않는다).

승인됨 발주(#251): 추천 항목과 제외 항목에 `approved`(그 품목이 든 APPROVED 발주서 요약, 없으면 null)가 붙는다. 칸은 `quantity`(승인됨 줄의 기본단위 수량 합계), `po_count`(발주서 수), `purchase_order_id`·`po_number`(번호가 가장 작은 발주서). 추천 계산에는 넣지 않는다(진행 중은 ORDERED만, S4). 예) 승인됨 56개가 있어도 추천 160은 그대로이고, 화면·슬랙이 "승인된 발주서에 56개"를 함께 보여 줘 같은 수량을 또 발주하지 않게 한다. 쿼리 1번이 늘고 품목 수와 무관하다.

품절 의심(#255): 제외 항목에 `current_stock`, `unit`, `stockout_suspected`를 더한다. `stockout_suspected`는 제외 코드가 `NO_SALES_30D`이고 현재고 ≤ 0이며 지금까지 순판매(SALE − 판매 정정)가 있으면 true다. 제외 코드와 우선순위(MISSING\_INFO → INSUFFICIENT\_DATA → NO\_SALES\_30D)는 그대로이고, 수량은 계산하지 않아 초안 만들기는 기존처럼 409 `NOT_RECOMMENDED`(NO\_SALES\_30D)다. 예) 40일 전 입고 100, 35일 전 100개 판매 → 재고 0, 30일 판매 0 → 품절 의심. 한 번도 안 팔리고 폐기로 0이 된 품목은 아니다. 쿼리 1번이 는다.

### 6) 추천으로 초안 만들기: POST /recommendations/drafts

```json
{
  "items": [
    { "product_id": 12, "quantity": 160 },
    { "product_id": 18, "quantity": 200 }
  ]
}
```

서버는 받은 품목의 추천을 다시 계산해 `recommended_quantity`와 `recommendation_reason`을 저장하고(화면이 보낸 값을 믿지 않는다), `quantity`는 사용자가 고친 값 그대로 둔다. 그래야 나중에 "추천 대비 수정 비율"을 잴 수 있다. 품목을 공급업체별로 묶어 공급업체당 DRAFT 발주서 1장에 담는다(S9). 그 공급업체의 DRAFT가 이미 있으면 새로 만들지 않고 품목만 추가한다(S10). 응답은 품목이 들어간 발주서 목록이고, 각 발주서에 `created: true`(새로 만든 것) 또는 `false`(기존 초안에 추가한 것)를 붙인다. 이미 그 초안에 같은 품목이 있으면 409 `DUPLICATE_ITEM`으로 막는다(임시 확정). 비활성 품목이나 기본 공급업체가 비활성인 품목은 초안을 만들 수 없다(409 `INACTIVE_REFERENCE`).

#40 구현에서 정한 것(2026-11-04): 한 요청의 `items`는 1~1,000개(넘으면 422, #184에서 100에서 올림), `quantity`는 1~100만, 추천 수량 칸을 보내면 422(서버만 정한다). 다시 계산했을 때 추천 대상이 아닌 품목(재고 충분·데이터 부족·30일 판매 없음)이 하나라도 있으면 409 `NOT_RECOMMENDED`로 전체를 거절한다(details에 품목별 `reason`: `ENOUGH_STOCK`·`INSUFFICIENT_DATA`·`NO_SALES_30D`). 같은 요청을 두 번 보내면 두 번째는 409 `DUPLICATE_ITEM`(details에 기존 초안 id·발주번호)이고 아무것도 바뀌지 않는다. 하나라도 막히면 앞 업체의 초안도 저장되지 않는다. 기본 통화가 외화인 공급업체, 또는 외화로 작성 중인 초안이 있는 공급업체의 품목이 하나라도 있으면 409 `FOREIGN_CURRENCY_SUPPLIER`로 전체를 거절한다(#267, 메시지에 업체 이름과 "작성 화면에서 직접 만드세요", details 에 `supplier_id`·`supplier_name`). 슬랙 초안도 같은 메시지를 보여 준다. 단가는 품목 단가(원), 납기는 오늘 + 리드타임, 운송비 조건·특약은 공급업체 기본값, 응답은 201과 `data: [발주서 + created]`. 동시 요청은 회사 행을 잠가 한 줄로 세운다(부분 고유 인덱스는 마지막 방어).

박스 설정 품목의 초안 요청은 `product_id`만 보내면 서버가 다시 계산한 추천량을 박스 수로 올림한다(#110). 박스 수를 직접 정하려면 `box_quantity`를 보낸다. `quantity`를 보내면 기존처럼 재고 단위로 발주한다. 두 수량 칸에 명시적으로 `null`을 보내면 422다. 박스 설정이 없는 품목에는 `quantity`가 필요하다. 박스 환산 후 수량 상한과 박스 설정 검사는 수동 발주와 같다.

## 권한과 오류 코드

### 역할별 허용

권한은 인터뷰 전이라 최소한으로 가정했다. 확정된 것은 승인만 관리자라는 점(R5)뿐이고, 나머지는 임시 확정이다.

| 동작 | 관리자 | 담당자 | 상태 |
| --- | --- | --- | --- |
| 직원 계정 생성·역할 변경·비활성 | 허용 | 막힘 | 임시 확정 |
| 회사 정보 수정(조회는 둘 다) | 허용 | 막힘 | 임시 확정 |
| 공급업체·품목 등록·수정·비활성 | 허용 | 허용 | 임시 확정 |
| 입고·출고·재고 조정·정정 등록 | 허용 | 허용 | 임시 확정 |
| 발주 초안 생성·수정, 추천으로 초안 만들기 | 허용 | 허용 | 임시 확정 |
| 발주 승인(approve) | 허용 | 막힘 | 확정 |
| 발주함 표시(order)·입고·취소 | 허용 | 허용 | 임시 확정 |
| 발주서 문서·엑셀 보기(승인 이후) | 허용 | 허용 | 임시 확정 |
| 모든 조회(재고·이력·추천·대시보드) | 허용 | 허용 | 임시 확정 |

권한 검사는 경로마다 서버에서 한다. 화면이 버튼을 숨기는 것은 편의일 뿐 보안이 아니다.

### 오류 코드

오류 응답의 `code`는 아래 중 하나다. 프론트는 code로 분기하고 message는 그대로 보여준다.

| code | HTTP | 언제 | 관련 규칙·시나리오 |
| --- | --- | --- | --- |
| UNAUTHENTICATED | 401 | 토큰이 없거나 만료됨 | 인증 |
| FORBIDDEN\_ROLE | 403 | 역할이 허용되지 않음(예: 담당자의 승인) | R5, S11 |
| NOT\_FOUND | 404 | 없는 id이거나 다른 회사의 id | R1, S8 |
| VALIDATION\_ERROR | 422 | 필수 칸 비어 있음, 수량이 1 미만·정수 아님, 리드타임이 음수, SALE인데 채널 없음, 조정·정정인데 사유 없음, 정정의 정정 | R7, R10 |
| INSUFFICIENT\_STOCK | 409 | 빼고 남는 재고가 0 미만이 되는 출고·감소 조정·정정 | R3 |
| OVER\_RECEIPT | 409 | 누적 입고량이 발주 수량을 넘음 | 확정 정책 |
| CORRECTION\_EXCEEDS | 409 | 한 이력에 대한 정정 수량 합계가 원래 수량을 넘음 | 정정 이력(A1) |
| INVALID\_STATUS | 409 | 현재 발주 상태에서 할 수 없는 동작(초안이 아닌데 수정, 승인 전 발주, ORDERED가 아닌 발주의 입고 정정 등) | R5 |
| CANNOT\_CANCEL\_RECEIVED | 409 | 입고 이력이 있는 발주 취소 | 확정 정책 |
| DUPLICATE\_TAX\_INVOICE | 409 | 같은 회사·같은 공급업체에 취소하지 않은 같은 번호의 세금계산서가 있음(#268) | 세금계산서 |
| ALREADY\_CANCELLED | 409 | 이미 취소한 세금계산서를 다시 취소(#268) | 세금계산서 |
| DUPLICATE\_ITEM | 409 | 같은 발주서(초안)에 같은 품목을 두 줄 넣거나 다시 넣음 | S10 |
| NOT\_RECOMMENDED | 409 | 추천으로 초안 만들기에서 다시 계산해 보니 추천 대상이 아닌 품목이 있음(details에 품목·사유, #40) | F8 |
| DUPLICATE\_DRAFT | 409 | 이미 DRAFT가 있는 공급업체에 새 발주서를 만듦. details에 기존 발주서 id·발주번호(#33) | S10 |
| FOREIGN\_CURRENCY\_SUPPLIER | 409 | 추천·슬랙 초안에 외화 공급업체(기본 통화 외화이거나 외화로 작성 중인 초안이 있는 업체)의 품목이 들어 있음. 전체 거절, 메시지에 업체 이름(#267) | 원가(#267) |
| FX\_DOCUMENT\_NOT\_READY | 409 | 외화 발주서의 문서·엑셀·메일(#267 PR 3 전 임시) | 원가(#267) |
| INACTIVE\_REFERENCE | 409 | 비활성 공급업체를 품목의 기본 공급업체로 고르거나(등록·수정, #26), 비활성 공급업체·품목을 새 발주서 작성·품목 추가·추천 초안 생성에 쓰거나, 비활성이 든 DRAFT를 승인. 출고·조정·정정, 이미 ORDERED인 발주의 입고, 발주 없는 직접 입고에는 내지 않는다 | 비활성 범위(A3) |
| EMAIL\_TAKEN | 409 | 이미 쓰는 이메일로 계정 생성 | F1 |
| LAST\_ADMIN | 409 | 회사의 마지막 활성 관리자를 담당자로 바꾸거나 비활성으로 바꿈(자기 자신 포함). 직원 변경은 회사 행을 잠근 뒤 대상 직원을 읽어 검사한다(#71) | F1 |
| DUPLICATE\_NAME | 409 | 같은 회사에 같은 이름의 공급업체를 등록하거나 그 이름으로 바꿈(앞뒤 공백 제거 후 비교, 다른 회사는 허용) | F2 |
| DUPLICATE\_SKU | 409 | 같은 회사에 같은 SKU의 품목을 등록하거나 그 SKU로 바꿈(공백 제거·대문자로 비교, 다른 회사는 허용) | F3 |
| CONFIRM\_REQUIRED | 409 | 큰 수량(30일 판매 × 3 초과)·비활성 품목 직접 입출고를 확인 없이 보냄. details.warnings 에 `LARGE_QUANTITY`·`INACTIVE_PRODUCT`, `confirm_warnings: true` 로 다시 보내면 처리(#190) | 입력 검증 |
| IDEMPOTENCY\_KEY\_REUSED | 422 | 같은 `Idempotency-Key` 로 다른 내용의 요청을 보냄(#190) | 입력 검증 |
| SUPPLIER\_LINK\_INVALID | 404 | 공급업체 확인 링크: 없는·만료·옛 토큰, 스위치 꺼짐, 토큰이 생길 수 없는 상태. 문장은 "링크가 만료되었거나 더 이상 쓸 수 없습니다" 하나로 같다(#265) | 공개 경로 |
| SUPPLIER\_REPLY\_CLOSED | 409 | 취소·입고 완료 발주에 확인·회신(보기만 가능, #265) | 공개 경로 |
| SUPPLIER\_REPLY\_LIMIT | 409 | 회신 납기를 이미 5번 바꾼 뒤 다른 날짜를 보냄. 같은 날짜 재전송·확인만은 해당 없음(#265) | 공개 경로 |
| CHAT\_DISABLED | 503 | 안내 챗봇 스위치가 꺼져 있음(#199) | 안내 챗봇 |
| CHAT\_RATE\_LIMITED | 429 | 같은 사용자가 1분에 5번을 넘겨 질문함. details.retry\_after\_seconds(#199) | 안내 챗봇 |
| CHAT\_DAILY\_LIMIT | 429 | 회사 오늘 챗봇 요청 상한에 닿음. details.limit(#199) | 안내 챗봇 |
| CHAT\_PII\_BLOCKED | 422 | 질문·이전 질문에 개인정보 모양이 있어 LLM 으로 보내지 않음. details 에 위치·종류만(#199) | 안내 챗봇 |
| HTTP\_ERROR | 400·405 등 | 위 코드에 해당하지 않는 프레임워크 오류(깨진 요청 본문, 허용하지 않는 메서드 등). 없는 경로는 NOT\_FOUND(`app/errors.py`) | 공통 |

에러가 날 때 어느 칸이 문제인지는 `details`에 칸 이름과 사유로 담는다(VALIDATION\_ERROR). 401과 403은 왜 실패했는지 최소한만 알려준다.

## 시나리오 S1\~S14와 API 대응, 열린 질문

정답 시나리오는 모두 위 엔드포인트로 재현할 수 있다. 구현 때 이 표가 자동 테스트의 뼈대가 된다.

| 번호 | 부르는 API | 기대 결과 |
| --- | --- | --- |
| S1 | GET /recommendations | items에 포함, recommended\_quantity 160 |
| S2 | GET /recommendations | items에 없음 |
| S3 | GET /recommendations | ORDERED 발주의 미입고 수량이 in\_transit에 들어가 추천 없음 |
| S4 | GET /recommendations | CANCELLED는 in\_transit 0, 추천 160 |
| S5 | GET /recommendations | excluded: NO\_SALES\_30D |
| S6 | GET /recommendations | excluded: INSUFFICIENT\_DATA |
| S7 | GET /recommendations | 기본 공급업체가 비활성인 품목은 excluded: MISSING\_INFO |
| S8 | 회사 X 토큰으로 GET /recommendations·GET /products/{Y의 id} | Y의 품목은 목록에 없고 상세는 404 |
| S9 | POST /recommendations/drafts | DRAFT 1장, 품목 2줄 |
| S10 | POST /recommendations/drafts(두 번) | 두 번째는 created: false, 새 발주서 없음 |
| S11 | 담당자 토큰으로 POST /purchase-orders/{id}/approve | 403 FORBIDDEN\_ROLE |
| S12 | GET /recommendations | 30일 판매 7, 리드타임 5, 안전재고 2, 가용재고 0 → recommended\_quantity 7(6.43 올림) (임시 확정) |
| S13 | SALE 100 등록 → POST /inventory-movements/{그 SALE id}/corrections(90) → GET /recommendations | 30일 판매 합계 10으로 계산 (임시 확정) |
| S14 | GET /recommendations | 첫 기록 10일 전, 30일 판매 0 → excluded: INSUFFICIENT\_DATA(NO\_SALES\_30D 아님) (임시 확정) |

### 열린 질문

아래는 사용자가 "일단 네 판단대로"라고 맡겨 11월 3일에 임시 확정한 것들이다. 나중에 바꿀 수 있다.

- 역할은 관리자·담당자 두 개로 시작한다. 읽기 전용 역할(창고 담당 등)은 인터뷰 후 필요하면 추가한다(임시 확정).
- 비활성이 된 품목이 들어 있는 DRAFT 발주서는 그대로 두되 승인 시점에 INACTIVE\_REFERENCE로 막는다(임시 확정).
- 토큰은 httpOnly 쿠키로 주고받는다(임시 확정). 쿠키의 SameSite=Lax·Secure 설정과 Next.js rewrites 방식은 확정이다(설계 원칙 표). 만료 시간은 구현할 때 정한다.
- 목록의 페이지 크기 기본값은 20, 정렬은 최신순이다(임시 확정).
- 작성자(누가 이력을 등록·승인했는지)를 응답에 내려줄 칸 이름은 ERD의 칸에 맞춘다.

추천 계산 시점은 "요청이 올 때 계산"으로 임시 확정했다. 최근 30일은 오늘 포함 30일, 데이터 부족은 품목의 첫 입출고 기록일부터 14일 미만으로 확정했다(ERD 문서와 같다). 다음 단계는 아키텍처 문서다.
