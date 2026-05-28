"""
CloudTrip metric pipeline validation — FastAPI test app.

검증 목표:
  1. prometheus_fastapi_instrumentator 가 표준 http 메트릭을 올바르게 노출하는지 확인
  2. 고카디널리티 라벨(user_id, request_id)이 있는 커스텀 카운터를 노출 →
     Alloy의 labeldrop 이 실제로 제거하는지 Grafana Cloud Mimir 에서 검증
  3. 안전한 라벨(endpoint)만 있는 카운터는 Mimir에 그대로 남아야 함

메트릭:
  cloudtrip_test_requests_total{endpoint, user_id, request_id}  ← user_id/request_id 제거 대상
  cloudtrip_test_searches_total{endpoint}                        ← endpoint 라벨만, 보존 대상
  http_request_duration_seconds{...}  (instrumentator 표준)     ← 보존 대상
"""
import threading
import time
import urllib.request
import uuid
import random

import uvicorn
from fastapi import FastAPI, Request
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator

app = FastAPI(title="cloudtrip-metric-test")

# ── 커스텀 메트릭 ─────────────────────────────────────────────────────────────
# 고카디널리티 라벨 포함 — Alloy의 labeldrop 검증용
TEST_REQUESTS = Counter(
    "cloudtrip_test_requests_total",
    "고카디널리티 라벨 포함 테스트 카운터. Mimir에서 user_id/request_id 라벨이 없어야 함.",
    ["endpoint", "user_id", "request_id"],
)

# 안전한 라벨만 — relabeling 후에도 endpoint 라벨이 Mimir에 남아있어야 함
TEST_SEARCHES = Counter(
    "cloudtrip_test_searches_total",
    "안전한 저카디널리티 라벨 테스트 카운터. Mimir에 endpoint 라벨이 보존되어야 함.",
    ["endpoint"],
)

# ── 라우트 ────────────────────────────────────────────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/flights/search")
def search_flights(origin: str = "ICN", dest: str = "NRT"):
    uid = f"user-{random.randint(1, 100_000)}"
    rid = str(uuid.uuid4())
    TEST_REQUESTS.labels(endpoint="/flights/search", user_id=uid, request_id=rid).inc()
    TEST_SEARCHES.labels(endpoint="/flights/search").inc()
    return {"origin": origin, "dest": dest, "results": []}

@app.get("/bookings/{booking_id}")
def get_booking(booking_id: str):
    uid = f"user-{random.randint(1, 100_000)}"
    rid = str(uuid.uuid4())
    TEST_REQUESTS.labels(endpoint="/bookings/{booking_id}", user_id=uid, request_id=rid).inc()
    return {"booking_id": booking_id}

@app.get("/payments/verify")
def verify_payment():
    uid = f"user-{random.randint(1, 100_000)}"
    rid = str(uuid.uuid4())
    TEST_REQUESTS.labels(endpoint="/payments/verify", user_id=uid, request_id=rid).inc()
    return {"verified": True}

# ── prometheus_fastapi_instrumentator 연결 ────────────────────────────────────
# /metrics 엔드포인트를 자동으로 노출 + 표준 http 메트릭 계측
Instrumentator().instrument(app).expose(app)

# ── 백그라운드 트래픽 생성기 ──────────────────────────────────────────────────
# Alloy 스크레이프(15s)가 시작되기 전부터 메트릭이 누적되도록 자동 요청 발생
ENDPOINTS = [
    "http://localhost:8000/health",
    "http://localhost:8000/flights/search?origin=ICN&dest=NRT",
    "http://localhost:8000/flights/search?origin=GMP&dest=CJU",
    "http://localhost:8000/bookings/BK-1234",
    "http://localhost:8000/payments/verify",
]

def _traffic_loop() -> None:
    """서버 기동 후 5s 대기, 이후 5s 간격으로 합성 트래픽 발생."""
    time.sleep(5)
    while True:
        for ep in ENDPOINTS:
            try:
                urllib.request.urlopen(ep, timeout=3)
            except Exception:
                pass
        time.sleep(5)

threading.Thread(target=_traffic_loop, daemon=True).start()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="info")
