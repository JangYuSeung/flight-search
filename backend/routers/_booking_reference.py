"""
[참고 코드 / 사용 안 함]

이 파일은 항공 검색 서비스가 booking_temp + 좌석 점유까지 책임지던 시절의 구현이다.
서비스 경계가 "검색 전용"으로 재정의되면서 본 라우터는 main.py에서 제외되었다.

예약+결제 서비스(예찬님 담당)가 동일/유사 로직을 구현할 때 참고용으로 보존한다.

이관 시 변경 권장 사항:
  - 인메모리 _store → DynamoDB booking_temp 테이블 + TTL 0분
  - Redis DECR seats:{flightNo}:{depDate} 추가 (좌석 점유 원자성)
  - 결제 PG 콜백 후 confirm 엔드포인트 추가
  - 환불·이탈 시 release 엔드포인트 추가
"""
import math
import uuid
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api", tags=["booking"])

# 로컬 개발용 인메모리 스토어
# 프로덕션 전환 시: DynamoDB booking_temp 테이블 + TTL 30분으로 교체
_store: dict = {}

SURCHARGE_KRW = 45_000   # 유류할증료 (더미 고정값)
TAX_KRW       = 28_000   # 공항세 (더미 고정값)
FALLBACK_RATE = 1_447    # 환율 fallback (KRW/USD)
TTL_MINUTES   = 30


class PrepareRequest(BaseModel):
    airline:     str = Field(..., min_length=2, max_length=3)
    airlineName: str
    flightNo:    str
    depTime:     str
    arrTime:     str
    depCity:     str = Field(..., min_length=3, max_length=3)
    arrCity:     str = Field(..., min_length=3, max_length=3)
    depDate:     str
    duration:    str
    priceKrw:    int = Field(..., gt=0)
    priceUsd:    int = Field(..., gt=0)
    seats:       int = Field(..., ge=0)
    guests:      int = Field(1, ge=1, le=9)


@router.post("/booking/prepare")
def booking_prepare(req: PrepareRequest):
    """
    임시 예약 생성 (수량 기반).
    - 인원 수(guests) 검증 후 bookingId 생성
    - 반환: { bookingId }  → 클라이언트는 booking.html?bookingId=... 로 이동
    - TTL 30분 후 자동 만료 (프로덕션: DynamoDB TTL)

    [좌석 기반으로 발전 시]
    PrepareRequest에 seats_selected: list[str] 추가,
    passengers 객체에 { count, seats } 확장만 하면 됨.
    bookingId 방식이라 외부 인터페이스 변경 없음.
    """
    if req.seats < req.guests:
        raise HTTPException(status_code=409, detail=f"잔여 좌석({req.seats}석)이 부족합니다.")

    booking_id = f"ord_{uuid.uuid4().hex[:12]}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=TTL_MINUTES)

    per_person_krw = req.priceKrw + SURCHARGE_KRW + TAX_KRW
    total_krw      = per_person_krw * req.guests
    total_usd      = math.ceil(total_krw / FALLBACK_RATE)

    _store[booking_id] = {
        "bookingId": booking_id,
        "flightInfo": {
            "airline":     req.airline,
            "airlineName": req.airlineName,
            "flightNo":    req.flightNo,
            "depTime":     req.depTime,
            "arrTime":     req.arrTime,
            "depCity":     req.depCity,
            "arrCity":     req.arrCity,
            "depDate":     req.depDate,
            "duration":    req.duration,
        },
        "pricing": {
            "basePriceKrw": req.priceKrw,
            "basePriceUsd": req.priceUsd,
            "surchargeKrw": SURCHARGE_KRW,
            "taxKrw":       TAX_KRW,
            "perPersonKrw": per_person_krw,
            "totalKrw":     total_krw,
            "totalUsd":     total_usd,
            "currency":     "KRW",
        },
        "passengers": {
            "count": req.guests,
            # 좌석 기반 전환 시 여기에 "seats": ["12A", "12B"] 추가
        },
        "status":    "PENDING",
        "expiresAt": expires_at.isoformat(),
        "_expires_ts": expires_at.timestamp(),
    }

    return {"bookingId": booking_id}


@router.get("/booking/{booking_id}")
def get_booking(booking_id: str):
    """
    임시 예약 데이터 조회.
    결제 페이지(booking.html)에서 bookingId로 호출하여 전체 데이터 수신.
    """
    record = _store.get(booking_id)
    if not record:
        raise HTTPException(status_code=404, detail="예약을 찾을 수 없습니다.")

    if datetime.now(timezone.utc).timestamp() > record["_expires_ts"]:
        _store.pop(booking_id, None)
        raise HTTPException(status_code=410, detail="예약이 만료되었습니다. 다시 검색해주세요.")

    # _expires_ts는 내부 필드이므로 응답에서 제외
    return {k: v for k, v in record.items() if not k.startswith("_")}
