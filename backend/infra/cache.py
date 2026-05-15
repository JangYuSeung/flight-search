"""
infra/cache.py — Valkey 캐시 래퍼

캐시 키 정책: List 키 단일 운영
  flights:{origin}:{destination}:{depart_date}
TTL: 30분 (CACHE_TTL_SECONDS)

단건 조회(time 지정)는 List를 받아서 메모리에서 필터링.
"""
import os
import json
from typing import Optional

from infra.aws import get_redis, USE_LOCAL

CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "1800"))

# UI에 노출할 캐시 백엔드 이름. 로컬은 fakeredis, 그 외 컨테이너/AWS는 Valkey.
CACHE_BACKEND_NAME = "fakeredis" if USE_LOCAL else "valkey"


def _list_key(origin: str, destination: str, depart_date: str) -> str:
    return f"flights:{origin}:{destination}:{depart_date}"


def get_flight_list(origin: str, destination: str, depart_date: str) -> Optional[list]:
    """캐시 조회. 없으면 None."""
    try:
        raw = get_redis().get(_list_key(origin, destination, depart_date))
        if raw:
            return json.loads(raw)
    except Exception as e:
        print(f"[cache] GET 실패(무시): {e}")
    return None


def set_flight_list(origin: str, destination: str, depart_date: str, flights: list) -> None:
    """캐시 저장 (TTL 30분). 실패해도 응답에 영향 없음."""
    try:
        get_redis().setex(
            _list_key(origin, destination, depart_date),
            CACHE_TTL,
            json.dumps(flights, ensure_ascii=False, default=str),
        )
    except Exception as e:
        print(f"[cache] SETEX 실패(무시): {e}")


def invalidate(origin: str, destination: str, depart_date: str) -> None:
    """수동 무효화 (관리용)."""
    try:
        get_redis().delete(_list_key(origin, destination, depart_date))
    except Exception as e:
        print(f"[cache] DEL 실패(무시): {e}")
