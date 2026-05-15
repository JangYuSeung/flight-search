"""
routers/flights.py — 항공편 검색 라우터

조회 흐름 (3단 폴백):
  1. Valkey 캐시 조회 (List 키, TTL 30분)
  2. MISS → DynamoDB or S3 영속 저장소 조회 (출발일 기준 분기)
  3. MISS → Travelpayouts API 호출 + 더미 생성 → 영속 저장 + 캐시 저장

쿼리 파라미터:
  origin       : 출발 공항 IATA 3자
  destination  : 도착 공항 IATA 3자
  date         : 출발일 YYYY-MM-DD
  time         : (선택) HH:MM — 있으면 해당 시간 항공편만 메모리 필터로 반환
"""
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Query, HTTPException

from flight_service import (
    get_api_anchor,
    generate_flights,
    get_exchange_rate,
    FlightDataUnavailable,
)
from infra import cache, storage
from infra.cache import CACHE_BACKEND_NAME

router = APIRouter(prefix="/api", tags=["flights"])

TIME_RE = re.compile(r"^[0-2][0-9]:[0-5][0-9]$")


def _filter_by_time(flights: list, time: Optional[str]) -> list:
    """time 파라미터가 주어지면 출발시간이 매칭되는 것만 반환."""
    if not time:
        return flights
    matched = []
    for f in flights:
        # "2026-07-01 16:15 (KST)" 형식에서 HH:MM 추출
        parts = f.get("출발시간", "").split(" ")
        if len(parts) >= 2 and parts[1] == time:
            matched.append(f)
    return matched


# 결제 페이지 진입·결제 직전 2단계에서 예약/결제 서비스(또는 프론트)가 호출
@router.get("/flights/validate")
def validate_flight(
    origin: str = Query(..., min_length=3, max_length=3, description="출발 공항 IATA (예: ICN)"),
    destination: str = Query(..., min_length=3, max_length=3, description="도착 공항 IATA (예: TYO)"),
    depDate: str = Query(..., description="출발일 YYYY-MM-DD"),
    depTime: str = Query(..., description="출발시각 HH:MM"),
    priceKrw: int = Query(..., gt=0, description="프론트가 표시한 가격 (원화)"),
):
    """
    항공편 가격 유효성 검증.

    DynamoDB GetItem(PK=origin#destination, SK=depDate#depTime) 으로 단건 조회 후:
      1. 항목 없음  → valid: false, reason: not_found
      2. expires_at 초과 → valid: false, reason: expired   (코드에서 직접 비교, TTL 지연 무관)
      3. 가격 불일치 → valid: false, reason: price_mismatch
      4. 전부 통과  → valid: true
    """
    org = origin.upper()
    dest = destination.upper()

    if not TIME_RE.match(depTime):
        raise HTTPException(status_code=400, detail="depTime 형식은 HH:MM 이어야 합니다 (예: 16:15)")

    item = storage.get_flight_item(org, dest, depDate, depTime)
    if item is None:
        return {"valid": False, "reason": "not_found"}

    # expires_at 코드 직접 비교 (DynamoDB TTL 지연에 의존하지 않음)
    expires_raw = item.get("expires_at")
    if expires_raw:
        try:
            expires_at = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
            if datetime.now(timezone.utc) > expires_at:
                return {"valid": False, "reason": "expired"}
        except ValueError:
            pass  # 파싱 불가 시 통과 (더미 데이터의 None 케이스 등)

    # 가격 일치 확인
    stored_price = item.get("가격_KRW")
    if stored_price is not None and stored_price != priceKrw:
        return {"valid": False, "reason": "price_mismatch", "storedPriceKrw": stored_price}

    return {
        "valid": True,
        "origin": org,
        "destination": dest,
        "depDate": depDate,
        "depTime": depTime,
        "storedPriceKrw": stored_price,
    }


# 항공편 검색
@router.get("/flights")
def get_flights(
    origin: str = Query(..., min_length=3, max_length=3, description="출발 공항 IATA (예: ICN)"),
    destination: str = Query(..., min_length=3, max_length=3, description="도착 공항 IATA (예: TYO)"),
    date: str = Query(..., description="출발일 YYYY-MM-DD"),
    time: Optional[str] = Query(None, description="(선택) 출발시간 HH:MM — 단건 조회 시"),
):
    """
    항공편 검색.

    캐시(Valkey) → 영속(DynamoDB/S3) → API 순서로 폴백.
    time 파라미터가 들어오면 결과 리스트에서 메모리 필터링 후 반환.
    """
    org = origin.upper()
    dest = destination.upper()

    if time and not TIME_RE.match(time):
        raise HTTPException(
            status_code=400,
            detail="time 파라미터 형식은 HH:MM 이어야 합니다 (예: 16:15)",
        )

    # 응답에 노출할 출처 식별자. 라우터 내에서 한 단계씩 갱신.
    source: str         # cache 백엔드 이름(valkey/fakeredis) / dynamodb / s3 / travelpayouts_api
    source_layer: str   # cache / storage / api (3단 폴백 계층)

    # ── 1단: Valkey/캐시 조회 ──────────────────────────────────
    flights = cache.get_flight_list(org, dest, date)
    source = CACHE_BACKEND_NAME
    source_layer = "cache"

    # ── 2단: 영속 저장소 조회 (DynamoDB or S3) ──────────────────
    if flights is None:
        flights, storage_backend = storage.load_flights_with_source(org, dest, date)
        if flights is not None:
            source = storage_backend        # "dynamodb" 또는 "s3"
            source_layer = "storage"
            cache.set_flight_list(org, dest, date, flights)

    # ── 3단: Travelpayouts API 호출 ────────────────────────────
    if flights is None:
        anchor = get_api_anchor(org, dest, date)
        if anchor is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    f"Travelpayouts API에서 {org}→{dest} ({date}) 데이터를 가져올 수 없습니다. "
                    "해당 노선·날짜의 캐시 데이터가 없거나 API 키를 확인해주세요."
                ),
            )

        rate = get_exchange_rate()
        try:
            flights = generate_flights(anchor, org, dest, date, rate)
        except FlightDataUnavailable as e:
            raise HTTPException(status_code=503, detail=str(e))

        source = "travelpayouts_api"
        source_layer = "api"

        storage.save_flights(org, dest, date, flights)
        cache.set_flight_list(org, dest, date, flights)

    # ── 시간 필터링 (단건 조회 의도) ────────────────────────────
    filtered = _filter_by_time(flights, time)
    if time and not filtered:
        raise HTTPException(
            status_code=404,
            detail=f"{org}→{dest} ({date}) {time} 출발 항공편이 없습니다.",
        )

    has_real_api = any(f.get("데이터출처") == "실제 API" for f in flights)

    return {
        "origin": org,
        "destination": dest,
        "date": date,
        "time": time,
        "source": source,              # valkey / fakeredis / dynamodb / s3 / travelpayouts_api
        "source_layer": source_layer,  # cache / storage / api  (3단 폴백 계층)
        "is_real_api": has_real_api,
        "count": len(filtered),
        "flights": filtered,
    }
