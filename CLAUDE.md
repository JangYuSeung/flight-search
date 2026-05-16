# CloudTrip — 항공 검색 서비스 (MSA) 개발 가이드

> **CloudTrip**: 글로벌 OTA(Online Travel Agency) 플랫폼
> 항공권 예매·결제 + 세계 관광지 정보 제공
> KDT MSP 6기 최종 프로젝트 — MSP 솔루션 아키텍트 직무 지원용
> 프로젝트 기간: 2026/04/27~2026/06/25
> 품평회 발표: 2026/06/30
> 팀원: 예찬(팀장), 소영, 유승, 세훈

---

## 1. 이 문서의 목적

이 CLAUDE.md는 **항공 검색 서비스 MSA**를 개발하기 위한 가이드야.
프로젝트 전체 흐름과 항공 검색 도메인의 요구사항·제약을 Claude가 매 세션마다 이해하도록 작성됨.
관광지·예약+결제·메인 등 다른 팀원 도메인은 인터페이스 수준만 기술하고 깊이 다루지 않음.

**추가 목적**: 이 프로젝트에 적합한 인프라 기술을 고안하고, 현재 결정된 인프라 기술이 정말로 프로젝트에 적합한지, 대체할 수 있는 기술은 없는지 함께 검증하기 위함.
미확정 항목은 `(검토 중)` 으로 표기.

---

## 2. 프로젝트 정체성

이 프로젝트는 **MSP 솔루션 아키텍트 직무 지원용**이야. 평가 포인트는:

- 개발 능력보다 **인프라·아키텍처 설계 역량**
- "왜 이 서비스를 선택했는가"에 대한 근거
- 시나리오 기반 아키텍처 (DR, MSA, 보안, 대규모 트래픽)
- 실무 MSP 수주 형태와 유사한 구조

따라서 코드 품질보다 **설계 의도와 근거**를 명확히 남기는 걸 우선.
멘토가 정기적으로 방향성을 검토함 — 멘토 피드백은 CLAUDE.md에 반영.

---

## 3. 선정 대주제 (전체 프로젝트)

- **단일 리전 운영** (추후 멀티리전 전환 가능성 열어둠)
  - 개발/테스트: 뭄바이 `ap-south-1`
  - 운영: 서울 `ap-northeast-2`
  - [멀티리전 확장 포인트] Active-Active 전환 시 도입 예정:
    Route 53 Latency-based Routing + Health Check Failover,
    DynamoDB Global Tables, Valkey Global Datastore, S3 CRR
- **현대적 아키텍처**: MSA, EKS, GitOps
- **GitOps + AI**: ArgoCD + AI 챗봇 (아키텍처 설계 집중)
- **보안**: 결제 검증, JWT 인증
- **대규모 트래픽 처리**: 캐싱, 비동기(MSK), 동시성 제어

---

## 4. 항공 검색 서비스 도메인 (내가 담당)

### 4-1. 핵심 책임 (Read-Only 검색 전용)

```
항공편 검색
  └─ 편도/왕복 검색, 가격 조회, 잔여좌석 정보 표시 (시드 고정 더미)
      ├─ 외부 API: Travelpayouts /v1/prices/cheap
      ├─ 캐시 레이어: ElastiCache for Valkey (Cluster Mode Disabled)
      └─ 영속 저장: DynamoDB On-Demand (6개월 이내) + S3 Standard-IA (6개월 이후/과거)

항공편 상세
  └─ 선택한 항공편 요약, 운임 규정(더미), 비행 정보(더미)

가격 유효성 검증
  └─ expires_at 기반 검증 API 제공 (예약+결제 서비스가 호출)
```

### 4-2. 책임 경계 (담당하지 않는 것)

```
❌ 임시 예약 생성 / 좌석 점유     → 예약+결제 서비스 (예찬님)
❌ 좌석 차감                      → 예약+결제 서비스 (예찬님)
❌ 결제 처리 / PG 연동            → 예약+결제 서비스 (예찬님)
❌ 예약 확정 / 환불 / 좌석 복구   → 예약+결제 서비스 (예찬님)

→ 본 서비스는 read-only 검색만 담당. 좌석 카운터·트랜잭션 일체 미보유.
```

### 4-3. 데이터 적재 전략 (S3 + 핫 DB 분리)

```
출발일 기준 분류 (FastAPI 라우터 진입 시점에 코드로 분기)
  └─ 오늘 ~ 6개월 이내     → DynamoDB On-Demand — 자주 조회, expires_at 기반 TTL
  └─ 6개월 이후 (먼 미래)  → S3 Standard-IA (조회 적음, 비용 절감)
  └─ 과거 데이터 (출발 후) → S3 (분석·통계용 아카이브)

분기 구현 방식:
  - Lambda / EventBridge 미사용
  - FastAPI 핸들러에서 `date` 파라미터 파싱 → `(date - today).days` 계산
  - 6개월(=180일) 임계값으로 핫 DB / S3 라우팅
  - 예) `if (depart_date - today).days <= 180: db.get(...) else: s3.get_object(...)`

이유:
  - 핫 DB는 자주 조회되는 데이터만 저장 → 비용 최적화
  - S3 Standard-IA로 콜드 데이터 보관 → 비용 70% 절감
  - 발표 포인트: "데이터 라이프사이클 기반 스토리지 분리"
  - Lambda 대신 앱 코드 분기 채택 이유:
    · 단순 임계값 비교라 별도 스케줄 작업 불필요
    · 콜드 스타트 / Lambda 인보크 비용 / IAM 권한 분리 비용 회피
    · 단일 트랜잭션 내에서 일관되게 분기 (이중 호출 없음)
```

---

## 5. 항공 API 핵심 사항 (반드시 숙지)

### 5-1. Travelpayouts `/v1/prices/cheap`

- **노선+날짜 기준 최저가 1건만 반환** (GDS 아님, 48시간 캐시 기반)
- 반환 필드: `price`, `airline`, `flight_number`, `departure_at`, `return_at`, `expires_at`
- `currency=KRW` 파라미터로 원화 반환 (기본값은 루블)
- `departure_at`은 **UTC** → KST 변환 필요 (+9시간)
- 분당 60req 제한, 월간 한도 없음

### 5-2. 실제 API vs 더미 구분 원칙 (오표기 금지)

```
API 데이터 있을 때:
  앵커 항공사 1건만 실제값
    ✅ 항공사 코드, 편명, 출발 시간, 가격, expires_at
    ❌ 도착시간, 소요시간, 잔여좌석, 경유여부, 좌석등급 (전부 더미)
  나머지 항공사 = 전부 더미

API 데이터 없을 때:
  is_real_api=False → 503 응답 (더미 fallback 금지)
  ⚠️ "실제 API" 로 절대 표기하지 않기
```

### 5-3. 시드 고정 더미 생성

같은 `(출발지, 도착지, 날짜, 항공사)` 조합은 항상 동일한 더미값을 반환해야 함.
이유: 재검색 시 결과 일관성 + 예약+결제 서비스가 가격 검증할 때 불일치 방지.

```python
seed = MD5(f"{origin}:{destination}:{depart_date}:{airline_code}") % 2**32
```

자세한 스펙은 `docs/api-dummy-spec.md` 참조.

---

## 6. 페이지 간 URL 파라미터 규칙 (팀 전체 통일)

### 6-1. 메인 → 항공 리스트
```
?origin=ICN&destination=TYO&departDate=2026-07-01&guests=1
```

### 6-2. 항공 리스트 → 항공 상세
```
?airline=BX&airlineName=에어부산&flightNo=BX169
&depTime=16:15&arrTime=18:45&depCity=ICN&arrCity=TYO
&depDate=2026-07-01&duration=2h30m&priceKrw=249300&priceUsd=173&seats=42
```

### 6-3. 항공 상세 → 결제 (예찬님 도메인 호출)
```
결제하기 클릭 시:
  POST {예찬님 서비스}/api/booking/prepare
    body: { 항공편 정보, guests }
  → bookingId 반환
  → booking.html?bookingId=ord_abc123 으로 이동
  (가격은 URL에 노출하지 않고 bookingId 방식 사용 — 보안)

본 서비스 책임: 위 POST에 들어갈 항공편 정보를 검색 결과로 정확히 제공할 것
인터페이스 명세: docs/payment-handoff.json
```

---

## 7. FastAPI 엔드포인트 (항공 검색 서비스)

```
GET  /api/flights?origin=&destination=&date=&time=  항공편 리스트(또는 단건) 반환
                                                     time은 선택, HH:MM 형식
GET  /api/flights/validate?flightNo=&priceKrw=      expires_at 유효성 체크
                                                     (예약+결제 서비스가 결제 직전 호출)
GET  /health                                         헬스체크
```

### 모듈 구조
```
backend/
├── main.py                    FastAPI 엔트리포인트
├── flight_service.py          API 호출 + 더미 생성 (도메인 로직)
├── routers/
│   ├── flights.py             /api/flights 라우터 (캐시→스토리지→API 3단 폴백)
│   └── _booking_reference.py  예약/결제 서비스 이관용 참고 코드
└── infra/
    ├── aws.py                 boto3 / Valkey(redis 클라이언트) 클라이언트 초기화
    ├── cache.py               Valkey 캐시 래퍼 (get/set/invalidate)
    └── storage.py             DynamoDB / S3 분기 저장 (is_hot_data로 6개월 기준)
```

❌ 본 서비스에서 제공하지 않음 (모두 예약+결제 서비스 담당):
- POST /api/booking/prepare
- GET  /api/booking/{bookingId}
- POST /api/booking/{bookingId}/confirm
- POST /api/booking/{bookingId}/release

---

## 8. 영속 저장소 구조 (DynamoDB)

> **DB 확정: DynamoDB On-Demand.**
> MongoDB(EC2/EKS Pod/Atlas) 옵션은 비용·운영부담·발표력 종합 비교 후 기각.
> 결정 근거 요약: 시나리오 B(100노선·6개월) 기준 월 비용 DynamoDB ≈ $4 vs Atlas M10 ≈ $72 vs StatefulSet ≈ $289.

```
flight_prices (항공편 핫 데이터) — 본 서비스 소유
  PK = "origin#destination"        (예: "ICN#TYO")
  SK = "depart_date#depTime"       (예: "2026-07-01#16:15")
  fields: 편명, 항공사코드, 가격_KRW, 출발시간, 도착시간, expires_at, ...
  TTL: 코드에서 expires_at 비교 (DynamoDB TTL 지연 미신뢰).
       향후 epoch 초 컬럼 추가 시 DynamoDB native TTL로 청소 자동화 가능.
  Capacity mode: On-Demand (자동 확장, 트래픽 예측 불필요)

조회 패턴:
  - 리스트: PK="ICN#TYO", SK begins_with "2026-07-01" → Query → 노선·날짜 전체
  - 단건:  PK="ICN#TYO", SK="2026-07-01#16:15"       → GetItem → 1건
```

❌ 본 서비스 소유 아님 (예약+결제 서비스 소유):
- `flight_seats` (좌석 카운터)
- `booking_temp` (임시 예약, TTL 10분)
- `bookings` (확정 예약)

---

## 9. 캐시 전략 (검색 성능 최적화)

> **캐시 확정: ElastiCache for Valkey (Cluster Mode Disabled).**
> 개발: `cache.t4g.micro` 단일 노드. 운영: Multi-AZ + replica 1 권장.
> 채택 이유: Redis SSPL 라이선스 회피 + Redis 와이어 호환(코드 변경 0) + Global Datastore로 멀티리전 즉시 확장 가능.

```
[검색 요청: origin, destination, date, (선택)time]
   ↓
캐시 GET "flights:{origin}:{destination}:{date}"   ← List 키 단일 운영
   ├── HIT  → time 있으면 메모리 필터링 후 반환
   └── MISS ↓
        출발일 임계값 분기 (FastAPI 코드 내)
          ├─ ≤ 6개월 → 핫 DB Query
          └─ >  6개월 OR 과거 → S3 GetObject
              ├── HIT  → 캐시 SETEX 30m → 메모리 필터 → 반환
              └── MISS ↓
                   Travelpayouts API 호출 + 더미 생성
                     ├── 성공 → 핫 DB Write + 캐시 SETEX → 반환
                     └── 실패 → 503 에러 (더미 fallback 금지)
```

- 캐시 TTL: 30분 (CACHE_TTL_SECONDS 환경변수)
- 키 전략: List 단일 운영 (`flights:ICN:TYO:2026-07-01`)
  · 단건 조회는 메모리에서 `depTime == "16:15"` 필터링
  · List/Item TTL 불일치로 인한 가격 mismatch 위험 회피
- 핫 DB TTL: expires_at 시점 자동 만료
- 외부 API 분당 60req 제한 → Circuit Breaker로 보호
- Valkey 고려 이유:
  · Redis 7.x 라이선스 변경(SSPL) 대응 — AWS가 밀고 있는 오픈소스 포크
  · Redis와 와이어 호환(코드 변경 없음) + AWS 관리형 + 비용 약간 저렴

---

## 10. 코드 작성 규칙

- Python: 타입 힌트 필수, 함수 단위 docstring
- 환경변수: `.env` 파일 사용, 코드에 직접 하드코딩 금지
- 가격 처리: `math.ceil(price / 100) * 100` (100원 올림 통일)
- 달러 변환: `math.ceil(krw / rate)` (1달러 올림)
- 시드 함수: `make_seed(origin, destination, date, airline)` 재사용
- CORS: 개발 `allow_origins=["*"]`, 프로덕션은 도메인 화이트리스트
- 한글 키 사용 중 (`항공사코드`, `편명` 등) — 영문 변환 시 팀과 합의 후 일괄 진행

---

## 11. 프로젝트 전체 인프라 기술 결정

```
리전           : 단일 리전 운영
                ─ 개발/테스트: ap-south-1 (Mumbai)
                ─ 운영:        ap-northeast-2 (Seoul)
                ─ [멀티리전 확장 포인트] 추후 Active-Active 전환 시:
                    Route 53 Latency-based Routing + Health Check Failover
                    DynamoDB Global Tables / Valkey Global Datastore / S3 CRR 도입

컴퓨팅         : EKS + Karpenter
                ─ 도메인별 Pod: auth / flight-search / tourism / booking+pay / main
                ─ Lambda: 메인 페이지 이메일 구독 처리 전용 (그 외 도메인 미사용)

프론트엔드     : S3 정적 웹사이트 호스팅 (nginx 컨테이너 미사용)
                ─ 호스팅 대상: 항공 검색 HTML / 관광지 HTML / 로그인·회원가입 HTML
                ─ config.js 패턴으로 API 엔드포인트 환경별 분리

DB             : DynamoDB On-Demand [확정] — 항공 검색 핫 데이터용
                ─ 채택 근거: MongoDB(EC2/EKS Pod/Atlas) 대비 비용·운영부담 모두 우위
                    · 시나리오 B(100노선) 월 비용: DynamoDB ≈ $4 / Atlas M10 ≈ $72 / StatefulSet ≈ $289
                    · 운영 부담: DynamoDB는 서버리스 (HA·백업·확장 자동)
                ─ 요구사항: 핫 데이터(≤6개월) 저장, expires_at 기반 TTL
                ─ [멀티리전 확장 포인트] Global Tables로 즉시 Active-Active 가능
                + RDS (MySQL/PostgreSQL) + RDS Proxy — 회원 정보(users), 예약 이력(bookings_archive)
                ─ 관광지 콘텐츠(이미지·텍스트)는 DB 미사용 → S3 직접 저장

캐시           : ElastiCache for Valkey [확정] (Cluster Mode Disabled)
                ─ 개발: cache.t4g.micro 단일 노드 / 운영: Multi-AZ + replica 1
                ─ 용도: 검색 결과 30분 캐시 / JWT Refresh Token / Rate Limit
                ─ 채택 근거: Redis SSPL 라이선스 회피 + 와이어 호환(코드 변경 0) + AWS 관리형
                ─ [멀티리전 확장 포인트] Valkey Global Datastore (1 primary + 최대 2 secondary)

스토리지       : S3
                ─ 항공 콜드 데이터 (출발일 6개월 이후 / 과거 아카이브)
                ─ 관광지 이미지·텍스트 데이터 (DB 미사용, S3 직접 저장)
                ─ 결제 영수증 / 로그
                ─ 정적 웹사이트 호스팅 (프론트엔드)
                ─ Standard-IA → Glacier 라이프사이클
                ─ [멀티리전 확장 포인트] S3 CRR 양방향 복제

데이터 라이프사이클: FastAPI 코드 내 출발일 분기 (Lambda/EventBridge 미사용)
                ─ ≤ 6개월 → DynamoDB
                ─ > 6개월 OR 과거 → S3

이벤트스트리밍 : MSK (Managed Streaming for Kafka) — 도메인 간 이벤트 (booking.confirmed, seat.released 등) [확정]

인증           : JWT (쿠키) + 캐시 Refresh Token  ※ 인증 서비스(세훈) 담당
모니터링       : CloudWatch + Container Insights (Prometheus/Grafana 추가 검토)
IaC            : Terraform
CI/CD          : GitLab + ArgoCD (GitOps)
시크릿         : AWS Secrets Manager — Travelpayouts API Key, PG Key, DB 자격증명
AI             : AI 챗봇 기능 추가 예정 (아키텍처 설계 집중)
                ─ 후보: GCP Vertex AI / AWS Bedrock / OpenAI API
                ─ 설계 포인트: 어느 Pod에서 호출할지, 인증 방식, 응답 캐싱 여부
보안           : WAF (OWASP Top10) + ACM(TLS) + IAM IRSA(Pod별 최소권한) + KMS
```

---

## 12. 개발 환경 실행

> 본 서비스는 **AWS 전용 런타임**. 로컬 mock(moto/fakeredis) 분기 없음.
> 따라서 실행 전에 ElastiCache Valkey / DynamoDB `flight_prices` 테이블이 실제로 존재해야 함.

### 12-1. EC2 컨테이너 실행 (개발 테스트)

```bash
# 1) 코드 가져오기 + .env 작성 (.env는 git에 안 들어있음)
git clone https://github.com/JangYuSeung/flight-search.git
cd flight-search
cp backend/.env.example backend/.env
# .env에 다음 5가지 채우기:
#   TRAVEL_TOKEN, AWS_REGION, DYNAMODB_TABLE_FLIGHTS, S3_BUCKET_FLIGHTS, VALKEY_HOST

# 2) 이미지 빌드 (Dockerfile 빌드 컨텍스트 = repo 루트)
docker build -f infra/Dockerfile -t cloudtrip/flight-search:dev .

# 3) 컨테이너 실행
docker run -d --name flight-search \
  -p 8080:8000 \
  --env-file backend/.env \
  cloudtrip/flight-search:dev

# 4) 동작 검증 (3단 폴백)
curl http://localhost:8080/health
curl "http://localhost:8080/api/flights?origin=ICN&destination=TYO&date=2026-08-15"
#   첫 호출: source=travelpayouts_api  (API → DynamoDB·Valkey 저장)
#   재호출:  source=valkey             (캐시 HIT)
#   캐시 비운 후: source=dynamodb       (DynamoDB HIT)
```

### 12-2. EKS Pod 배포 (운영)

ECR에 이미지 push 후 K8s manifest 적용:
```bash
kubectl apply -k infra/k8s
kubectl -n cloud-trip get pods,svc
```

자세한 manifest 구조: `infra/k8s/` 디렉토리 (namespace / SA(IRSA) / ConfigMap / Secret / Deployment / Service / HPA / Kustomization).

### 12-3. 자격증명 우선순위 (boto3 표준)

1. EKS Pod → **IRSA** (`ServiceAccount`에 IAM Role ARN 어노테이션, 권장)
2. EC2 → **Instance Profile** (.env의 AWS_ACCESS_KEY는 비워둘 것)
3. 그 외 → `.env`의 `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`

### 12-4. CLI 단독 검증 (선택)

```bash
# 디폴트: API 데이터 없으면 503으로 중단 (라우터와 동일 정책)
python backend/flight_service.py

# 더미 생성 로직 자체를 검증하고 싶을 때만 fallback 허용
ALLOW_DUMMY_FALLBACK=true python backend/flight_service.py
```

---

## 13. 참조 문서

- API 스펙 + 더미데이터 정의서: `docs/api-dummy-spec.md`
- 예약+결제 서비스 인터페이스 명세: `docs/payment-handoff.json` (예찬님 도메인 계약)
- 프로젝트 계획서: `docs/project-plan.md`
- 멘토 피드백 기록: `docs/mentor-feedback.md` (회차별 기록)

---

## 14. 절대 하지 말 것

- `.env` 파일을 git에 커밋하지 않기
- `is_real_api=False` 인데 `데이터출처: "실제 API"` 로 표기하지 않기
- 더미 앵커에 `expires_at` 값을 설정하지 않기 (None 유지)
- 본 검색 서비스에서 좌석 차감(DECR) / 임시 예약 생성하지 않기 — 예찬님 도메인
- 가격을 URL 파라미터에 평문으로 노출하지 않기 (결제는 bookingId 방식)
- `flight_service.py`의 데이터를 프론트에서 직접 import하지 않기 — FastAPI 통해서만
- 같은 검색 조건에서 매번 다른 더미값이 나오게 하지 않기 (시드 고정 필수)
- API 데이터 조회 실패 시 더미로 fallback하지 않기 (503 응답)

---

## 15. 작업 기록 자동화

하루 작업이 끝난 마지막 세션에서 아래 멘트를 입력하면 자동으로 기록됨:

> **"오늘 작업 기록해줘"**

### Claude가 실행하는 작업 순서

1. 오늘 날짜 기준으로 아래 경로의 JSONL 파일 목록 조회 (파일 수정일 필터)
   ```
   C:\Users\user\.claude\projects\c--Users-user-workspace-CloudTrip-Project-----api--travelpayouts-------\*.jsonl
   ```
2. 각 JSONL에서 `isSidechain: false`인 `user`/`assistant` 메시지만 파싱
3. 현재 세션 컨텍스트 + 오늘 다른 세션 내용을 종합해 작업 내용 추출
4. **Notion 하위 페이지 생성** (부모: https://www.notion.so/361e233a8b4d80859614e23c0c5b6f73)
   - 제목: `M.DD` (예: `5.15`)
   - 섹션: 요약 / 작업항목 표 / 결정사항(이유도 있다면 기재) / 다음 할 일
5. **Google Docs WBS용 요약 텍스트 출력** (사용자가 수동 붙여넣기)
   ```
   [유승] M.DD
   - 할당 작업: ...
   - 작업 내용: ...
   - 관련 링크: (Notion 페이지 URL)
   - 달성: ✅ 완료 / 🔄 진행중
   ```

> Google Docs 직접 편집은 현재 불가 (MCP 미지원) — 수동 붙여넣기 필요
