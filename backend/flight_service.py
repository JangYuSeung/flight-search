"""
flight_search_fixed.py
실제 Travelpayouts API 앵커 + 시드 고정 더미 혼합 항공편 검색

실행 결과:
  - API 데이터 있을 때: 앵커 항공사 1건은 실제값, 나머지는 더미
  - API 데이터 없을 때: 전체 더미 (데이터출처 정확히 표기)
"""

import os
import json
import math
import random
import hashlib
import requests
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv('TRAVEL_TOKEN')
KST   = timezone(timedelta(hours=9))

# ── 노선별 항공사 + 편번호 범위 ────────────────────────────────
ROUTE_AIRLINES = {
    ("ICN", "TYO"): [
        {"code": "KE", "flight_range": (701, 799)},
        {"code": "OZ", "flight_range": (101, 199)},
        {"code": "LJ", "flight_range": (201, 299)},
        {"code": "BX", "flight_range": (101, 199)},
        {"code": "7C", "flight_range": (901, 999)},
        {"code": "MM", "flight_range": (201, 299)},
    ],
    ("ICN", "NRT"): [
        {"code": "KE", "flight_range": (701, 720)},
        {"code": "OZ", "flight_range": (101, 120)},
        {"code": "NH", "flight_range": (861, 870)},
        {"code": "JL", "flight_range": (951, 960)},
        {"code": "7C", "flight_range": (901, 910)},
    ],
    ("ICN", "BKK"): [
        {"code": "KE", "flight_range": (651, 660)},
        {"code": "OZ", "flight_range": (741, 750)},
        {"code": "TG", "flight_range": (635, 640)},
        {"code": "7C", "flight_range": (2401, 2410)},
    ],
    ("ICN", "SIN"): [
        {"code": "KE", "flight_range": (643, 650)},
        {"code": "OZ", "flight_range": (751, 760)},
        {"code": "SQ", "flight_range": (601, 610)},
        {"code": "TR", "flight_range": (801, 810)},
    ],
    ("ICN", "LAX"): [
        {"code": "KE", "flight_range": (11, 20)},
        {"code": "OZ", "flight_range": (201, 210)},
        {"code": "AA", "flight_range": (280, 290)},
        {"code": "UA", "flight_range": (891, 900)},
    ],
}

# 정의되지 않은 노선용 fallback (모든 노선에 공통 적용)
DEFAULT_AIRLINES = [
    {"code": "KE", "flight_range": (100, 999)},
    {"code": "OZ", "flight_range": (100, 999)},
    {"code": "7C", "flight_range": (100, 999)},
    {"code": "LJ", "flight_range": (100, 999)},
    {"code": "TW", "flight_range": (100, 999)},
]

ROUTE_DURATION = {
    ("ICN", "TYO"): 150,
    ("ICN", "NRT"): 150,
    ("ICN", "BKK"): 360,
    ("ICN", "SIN"): 390,
    ("ICN", "LAX"): 660,
}

DEPARTURE_SLOTS = [
    "06:30", "07:00", "08:00", "09:00", "09:30",
    "10:00", "11:00", "12:00", "13:30", "14:00",
    "15:00", "16:00", "16:30", "17:00", "18:00",
    "19:00", "20:00", "21:00", "22:00",
]

AIRLINE_NAMES = {
    "KE": "대한항공",       "OZ": "아시아나항공",  "LJ": "진에어",
    "7C": "제주항공",       "BX": "에어부산",      "RS": "에어서울",
    "TW": "티웨이항공",     "ZE": "이스타항공",    "AA": "아메리칸항공",
    "UA": "유나이티드항공", "NH": "전일본공수",    "JL": "일본항공",
    "SQ": "싱가포르항공",   "TG": "타이항공",      "TR": "스쿠트",
    "MM": "피치항공",       "CX": "캐세이퍼시픽",  "MU": "중국동방항공",
}


# ══════════════════════════════════════════════════════════════
# 유틸 함수
# ══════════════════════════════════════════════════════════════

def round_up_to_100(price_krw: int) -> int:
    """100원 단위 올림: 249,259 → 249,300"""
    return math.ceil(price_krw / 100) * 100


def round_up_to_dollar(price_usd: float) -> int:
    """1달러 단위 올림: 182.3 → 183"""
    return math.ceil(price_usd)


def krw_to_usd(price_krw: int, rate: float) -> int:
    return round_up_to_dollar(price_krw / rate)


def make_seed(origin: str, destination: str, depart_date: str, airline_code: str) -> int:
    """출발지+도착지+날짜+항공사 조합 → 고정 시드"""
    raw = f"{origin}:{destination}:{depart_date}:{airline_code}"
    return int(hashlib.md5(raw.encode()).hexdigest(), 16) % (2 ** 32)


def fixed_random(seed: int) -> random.Random:
    rng = random.Random()
    rng.seed(seed)
    return rng


def utc_to_kst_slot(utc_str: str) -> str:
    """
    UTC 문자열 → KST HH:MM 반환.
    파싱 실패 시 None이 아닌 기본 슬롯 반환 (호출 측 안전성 보장).
    """
    if not utc_str:
        return "09:00"
    try:
        dt = datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
        return dt.astimezone(KST).strftime("%H:%M")
    except Exception:
        return "09:00"


# ══════════════════════════════════════════════════════════════
# 환율 조회
# ══════════════════════════════════════════════════════════════

def get_exchange_rate() -> float:
    """실시간 USD/KRW 환율 조회. 실패 시 1,380원 fallback."""
    try:
        res = requests.get("https://open.er-api.com/v6/latest/USD", timeout=5)
        if res.status_code == 200:
            rate = res.json()["rates"].get("KRW", 1380)
            print(f"💱 환율 조회 성공: 1 USD = {rate:,.0f} KRW")
            return float(rate)
    except Exception:
        pass
    print("⚠️  환율 조회 실패 → 기본값 1,380원 사용")
    return 1380.0


# ══════════════════════════════════════════════════════════════
# Travelpayouts API 호출
# ══════════════════════════════════════════════════════════════

def get_api_anchor(origin: str, destination: str, depart_date: str):
    """
    실제 API에서 해당 노선 최저가 1건 조회 (앵커).
    성공 시 dict 반환, 실패 또는 데이터 없으면 None 반환.
    """
    if not TOKEN:
        print("⚠️  TRAVEL_TOKEN 환경변수 없음 → API 호출 건너뜀")
        return None

    url    = "https://api.travelpayouts.com/v1/prices/cheap"
    params = {
        "origin":      origin,
        "destination": destination,
        "depart_date": depart_date,
        "token":       TOKEN,
        "currency":    "KRW",
    }
    try:
        res  = requests.get(url, params=params, timeout=10)
        data = res.json()
        if data.get("success"):
            raw = data.get("data", {}).get(destination, {})
            if raw:
                first = raw[list(raw.keys())[0]]
                return {
                    "price_krw":   first["price"],
                    "airline":     first["airline"],
                    "flight_no":   str(first["flight_number"]),
                    "departure":   first["departure_at"],   # UTC
                    "expires_at":  first["expires_at"],
                    "is_real_api": True,
                }
    except Exception as e:
        print(f"⚠️  API 호출 실패: {e}")
    return None


# ══════════════════════════════════════════════════════════════
# 더미 기본 앵커 생성 (API 데이터 없을 때)
# ══════════════════════════════════════════════════════════════

def get_dummy_anchor(origin: str, destination: str, depart_date: str):
    """
    API 데이터가 없을 때 사용하는 기본 앵커.
    노선별 현실적인 가격 범위를 시드로 고정 생성.
    is_real_api = False 로 명확히 구분.
    """
    BASE_PRICES = {
        ("ICN", "TYO"): (220000, 320000),
        ("ICN", "NRT"): (220000, 320000),
        ("ICN", "BKK"): (280000, 420000),
        ("ICN", "SIN"): (300000, 480000),
        ("ICN", "LAX"): (700000, 1100000),
    }
    lo, hi = BASE_PRICES.get((origin, destination), (250000, 400000))

    seed  = make_seed(origin, destination, depart_date, "BASE")
    rng   = fixed_random(seed)
    price = round_up_to_100(rng.randint(lo, hi))

    # ROUTE_AIRLINES에 없는 노선이면 DEFAULT_AIRLINES 사용 (KeyError 방지)
    route_airlines = ROUTE_AIRLINES.get((origin, destination), DEFAULT_AIRLINES)
    anchor_airline = fixed_random(seed + 99).choice(route_airlines)["code"]

    # 앵커 항공사 편번호도 시드 고정
    flight_no = "700"  # fallback
    for a in route_airlines:
        if a["code"] == anchor_airline:
            fmin, fmax = a["flight_range"]
            flight_no  = str(fixed_random(seed + 100).randint(fmin, fmax))
            break

    return {
        "price_krw":   price,
        "airline":     anchor_airline,
        "flight_no":   flight_no,
        "departure":   None,   # 더미 앵커는 출발 시간을 generate_flights에서 시드로 결정
        "expires_at":  None,
        "is_real_api": False,
    }


# ══════════════════════════════════════════════════════════════
# 항공편 리스트 생성
# ══════════════════════════════════════════════════════════════

def generate_flights(anchor: dict, origin: str, destination: str,
                     depart_date: str, rate: float) -> list:
    """
    앵커 1건 기반으로 전체 항공편 리스트 생성.
    anchor['is_real_api'] == True  → 앵커 항공사는 실제 API 값
    anchor['is_real_api'] == False → 전체 더미
    """
    route_key      = (origin, destination)
    route_airlines = list(ROUTE_AIRLINES.get(route_key, DEFAULT_AIRLINES))  # 원본 보호
    duration_min   = ROUTE_DURATION.get(route_key, 180)
    anchor_krw     = anchor["price_krw"]
    anchor_airline = anchor["airline"]
    is_real_api    = anchor["is_real_api"]

    # 실제 API 앵커 항공사가 노선 리스트에 없으면 선두에 동적 삽입.
    # 없으면 루프에서 is_anchor==True 가 한 번도 안 걸려 전부 더미가 됨.
    if is_real_api and not any(a["code"] == anchor_airline for a in route_airlines):
        route_airlines.insert(0, {"code": anchor_airline, "flight_range": (1, 999)})

    flights    = []
    used_slots = []

    for airline_info in route_airlines:
        code       = airline_info["code"]
        fmin, fmax = airline_info["flight_range"]

        seed = make_seed(origin, destination, depart_date, code)
        rng  = fixed_random(seed)

        is_anchor = (code == anchor_airline)

        if is_anchor:
            # ── 앵커 항공사 처리 ──────────────────────────────
            flight_no = f"{code}{anchor['flight_no']}"
            price_krw = round_up_to_100(anchor_krw)

            if is_real_api:
                # 실제 API: UTC departure_at → KST HH:MM
                slot = utc_to_kst_slot(anchor["departure"])
                source = "실제 API"
            else:
                # 더미 앵커: 시드 기반 슬롯 선택
                slot = fixed_random(seed + 101).choice(DEPARTURE_SLOTS)
                source = "더미(시드 고정)"

        else:
            # ── 나머지 항공사 더미 ────────────────────────────
            flight_no = f"{code}{rng.randint(fmin, fmax)}"

            available = [s for s in DEPARTURE_SLOTS if s not in used_slots]
            if not available:
                available = DEPARTURE_SLOTS
            slot = rng.choice(available)

            markup    = rng.uniform(0.95, 1.40)
            price_krw = round_up_to_100(int(anchor_krw * markup))
            source    = "더미(시드 고정)"

        used_slots.append(slot)

        price_usd = krw_to_usd(price_krw, rate)
        dep_dt    = datetime.strptime(f"{depart_date} {slot}", "%Y-%m-%d %H:%M")
        arr_dt    = dep_dt + timedelta(minutes=duration_min)

        initial_seats = fixed_random(seed + 1).randint(10, 60)

        flights.append({
            "항공사코드":      code,
            "항공사명":       AIRLINE_NAMES.get(code, code),
            "편명":           flight_no,
            "출발시간":       dep_dt.strftime("%Y-%m-%d %H:%M (KST)"),
            "도착시간":       arr_dt.strftime("%Y-%m-%d %H:%M (KST)"),
            "소요시간":       f"{duration_min // 60}시간 {duration_min % 60}분",
            "가격_KRW":       price_krw,
            "가격_USD":       price_usd,
            "가격표시_KRW":   f"{price_krw:,} KRW",
            "가격표시_USD":   f"$ {price_usd:,}",
            "잔여좌석_초기값": initial_seats,
            "잔여좌석_표시":  f"{initial_seats}석",
            "데이터출처":     source,
            "경유여부":       "직항(더미)",
            "좌석등급":       "이코노미(더미)",
            "expires_at":     anchor.get("expires_at") if is_anchor and is_real_api else None,
        })

    flights.sort(key=lambda x: x["가격_KRW"])
    for i, f in enumerate(flights, 1):
        f["순번"] = i

    return flights


# ══════════════════════════════════════════════════════════════
# 메인 검색 함수
# ══════════════════════════════════════════════════════════════

class FlightDataUnavailable(RuntimeError):
    """Travelpayouts API 데이터가 없을 때 발생. 라우터는 이 예외를 503으로 매핑."""


def search_flights(origin: str, destination: str, depart_date: str, rate: float) -> list:
    """
    1. 실제 API 호출 시도
    2. API 데이터 있으면 → 실제 앵커 + 더미 혼합
    3. API 데이터 없으면 → FlightDataUnavailable 예외 (CLAUDE.md §14 정책)

    CLI 디버깅 시 더미 fallback이 필요하면 ALLOW_DUMMY_FALLBACK=true 환경변수를 설정.
    운영 환경(EKS Pod)에서는 절대 설정하지 말 것.
    """
    print(f"\n🔍 {origin} → {destination} ({depart_date}) 검색 중...")

    anchor = get_api_anchor(origin, destination, depart_date)

    if anchor:
        print(f"✅ 실제 API 앵커: {anchor['airline']}{anchor['flight_no']}  "
              f"{anchor['price_krw']:,} KRW  (만료: {anchor['expires_at']})")
    else:
        allow_dummy = os.getenv("ALLOW_DUMMY_FALLBACK", "false").lower() == "true"
        if not allow_dummy:
            raise FlightDataUnavailable(
                f"Travelpayouts API에서 {origin}→{destination} ({depart_date}) 데이터를 가져올 수 없습니다."
            )
        print("⚠️  ALLOW_DUMMY_FALLBACK=true → CLI 검증용 더미 생성")
        anchor = get_dummy_anchor(origin, destination, depart_date)
        print(f"   더미 앵커: {anchor['airline']}{anchor['flight_no']}  "
              f"{anchor['price_krw']:,} KRW")

    return generate_flights(anchor, origin, destination, depart_date, rate)


# ══════════════════════════════════════════════════════════════
# 터미널 출력
# ══════════════════════════════════════════════════════════════

def print_results(flights: list, origin: str, destination: str,
                  depart_date: str, rate: float):
    has_real = any(f["데이터출처"] == "실제 API" for f in flights)

    print("\n" + "=" * 70)
    print(f"  ✈  {origin} → {destination}  |  출발일: {depart_date}")
    print(f"  💱 적용 환율: 1 USD = {rate:,.0f} KRW")
    print(f"  📋 검색 결과: {len(flights)}건 (가격 오름차순)")
    if not has_real:
        print(f"  ⚠️  전체 더미 데이터 (해당 날짜 API 캐시 없음)")
    print("=" * 70)

    for f in flights:
        tag = "🟢 실제 API" if f["데이터출처"] == "실제 API" else "🔸 더미"
        print(f"\n  [{f['순번']}] {f['항공사명']} ({f['항공사코드']})  "
              f"편명: {f['편명']}  {tag}")
        print(f"      출발: {f['출발시간']}  →  도착: {f['도착시간']}")
        print(f"      소요: {f['소요시간']}  |  경유: {f['경유여부']}")
        print(f"      가격: {f['가격표시_KRW']}  /  {f['가격표시_USD']}")
        print(f"      잔여: {f['잔여좌석_표시']}")

    print("\n" + "=" * 70)
    best = flights[0]
    print(f"  💡 최저가: {best['항공사명']} {best['편명']}  "
          f"{best['가격표시_KRW']}  /  {best['가격표시_USD']}")
    print("=" * 70 + "\n")


# ══════════════════════════════════════════════════════════════
# 실행
# ══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys

    print("🚀 항공편 검색 (실제 API + 더미 혼합)")
    print("   [INFO] 더미 fallback이 필요하면: ALLOW_DUMMY_FALLBACK=true python flight_service.py")

    origin      = input("출발 공항 IATA (예: ICN): ").strip().upper()
    destination = input("도착 공항 IATA (예: TYO): ").strip().upper()
    depart_date = input("출발일 (YYYY-MM-DD):       ").strip()

    rate = get_exchange_rate()
    try:
        flights = search_flights(origin, destination, depart_date, rate)
    except FlightDataUnavailable as e:
        print(f"\n❌ {e}")
        print("   해당 노선·날짜의 캐시가 Travelpayouts에 없습니다 (라우터에서는 503 반환).")
        sys.exit(1)
    print_results(flights, origin, destination, depart_date, rate)

    # ── JSON 저장 ──────────────────────────────────────────────
    filename = f"flights_{origin}_{destination}_{depart_date}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(flights, f, ensure_ascii=False, indent=4)
    print(f"💾 JSON 저장 완료: {filename}\n")

    # ── 고정값 검증 ────────────────────────────────────────────
    print("🔁 고정값 검증 (동일 조건 재실행)")
    flights2 = search_flights(origin, destination, depart_date, rate)
    match    = all(
        f1["편명"] == f2["편명"] and f1["가격_KRW"] == f2["가격_KRW"]
        for f1, f2 in zip(flights, flights2)
    )
    print(f"{'✅ 편명/가격 모두 동일' if match else '❌ 값이 다름'}\n")

    # ── 데이터출처 요약 ────────────────────────────────────────
    print("📋 데이터출처 요약")
    for f in flights:
        print(f"  [{f['순번']}] {f['편명']:>8}  {f['데이터출처']}")