"""
infra/storage.py — DynamoDB / S3 영속 저장 (출발일 기준 분기)

분기 정책:
  출발일 - 오늘 <= 180일  →  DynamoDB (Hot)
  출발일 - 오늘 >  180일  →  S3 Standard-IA (Cold)
  과거 데이터 (출발일 < 오늘)도 S3로 (분석/아카이브)

DynamoDB 키:
  PK = origin#destination       (예: "ICN#TYO")
  SK = depart_date#depTime      (예: "2026-07-01#16:15")
  → 단건 조회 가능 (GetItem)
  → 노선·날짜 리스트 조회 가능 (Query begins_with)

S3 키:
  flights/{origin}-{destination}/{depart_date}.json
  → 노선·날짜 단위 1개 JSON 객체 (리스트 통째로)
"""
import os
import json
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional

from infra.aws import (
    dynamodb,
    s3,
    DYNAMODB_TABLE_FLIGHTS,
    S3_BUCKET_FLIGHTS,
)

KST = timezone(timedelta(hours=9))
HOT_DATA_DAYS = int(os.getenv("HOT_DATA_DAYS", "180"))


def is_hot_data(depart_date: str) -> bool:
    """출발일이 오늘 + 6개월 이내면 True."""
    try:
        dep = datetime.strptime(depart_date, "%Y-%m-%d").date()
        today = datetime.now(KST).date()
        diff = (dep - today).days
        return 0 <= diff <= HOT_DATA_DAYS
    except Exception:
        # 파싱 실패 시 보수적으로 Hot 처리 (DynamoDB로)
        return True


# ──────────────────────────────────────────────────────────────
# DynamoDB 직렬화 헬퍼
# ──────────────────────────────────────────────────────────────

def _to_dynamo(obj):
    """float → Decimal 변환 (DynamoDB는 float 미지원)."""
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _to_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_dynamo(v) for v in obj]
    return obj


def _from_dynamo(obj):
    """Decimal → int/float 역변환."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _from_dynamo(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_from_dynamo(v) for v in obj]
    return obj


def _extract_dep_time(flight: dict) -> str:
    """flight['출발시간'] = '2026-07-01 16:15 (KST)' → '16:15' 추출."""
    raw = flight.get("출발시간", "")
    # "2026-07-01 16:15 (KST)" 형식 가정
    try:
        return raw.split(" ")[1]
    except Exception:
        return "00:00"


# ──────────────────────────────────────────────────────────────
# DynamoDB 저장/조회
# ──────────────────────────────────────────────────────────────

def _save_to_dynamodb(origin: str, destination: str, depart_date: str, flights: list) -> None:
    table = dynamodb.Table(DYNAMODB_TABLE_FLIGHTS)
    pk = f"{origin}#{destination}"
    with table.batch_writer() as batch:
        for f in flights:
            dep_time = _extract_dep_time(f)
            item = {
                "pk": pk,
                "sk": f"{depart_date}#{dep_time}",
                "depart_date": depart_date,
                "dep_time": dep_time,
                **_to_dynamo(f),
            }
            batch.put_item(Item=item)
    print(f"[storage] DynamoDB 저장: {pk} / {depart_date} / {len(flights)}건")


def _load_from_dynamodb(origin: str, destination: str, depart_date: str) -> Optional[list]:
    table = dynamodb.Table(DYNAMODB_TABLE_FLIGHTS)
    try:
        resp = table.query(
            KeyConditionExpression="pk = :pk AND begins_with(sk, :sk)",
            ExpressionAttributeValues={
                ":pk": f"{origin}#{destination}",
                ":sk": f"{depart_date}#",
            },
        )
        items = resp.get("Items", [])
        if not items:
            return None
        # 저장 시 추가한 메타 필드 제거 후 원본 형태로 복원
        flights = []
        for it in items:
            it = _from_dynamo(it)
            for meta_key in ("pk", "sk", "depart_date", "dep_time"):
                it.pop(meta_key, None)
            flights.append(it)
        flights.sort(key=lambda x: x.get("가격_KRW", 0))
        return flights
    except Exception as e:
        print(f"[storage] DynamoDB 조회 실패: {e}")
        return None


# ──────────────────────────────────────────────────────────────
# S3 저장/조회
# ──────────────────────────────────────────────────────────────

def _s3_key(origin: str, destination: str, depart_date: str) -> str:
    return f"flights/{origin}-{destination}/{depart_date}.json"


def _save_to_s3(origin: str, destination: str, depart_date: str, flights: list) -> None:
    key = _s3_key(origin, destination, depart_date)
    body = json.dumps(flights, ensure_ascii=False, default=str).encode("utf-8")
    s3.put_object(
        Bucket=S3_BUCKET_FLIGHTS,
        Key=key,
        Body=body,
        ContentType="application/json",
        StorageClass="STANDARD_IA",  # 콜드 데이터라 IA 사용
    )
    print(f"[storage] S3 저장: s3://{S3_BUCKET_FLIGHTS}/{key} ({len(flights)}건)")


def _load_from_s3(origin: str, destination: str, depart_date: str) -> Optional[list]:
    key = _s3_key(origin, destination, depart_date)
    try:
        resp = s3.get_object(Bucket=S3_BUCKET_FLIGHTS, Key=key)
        return json.loads(resp["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None
    except Exception as e:
        # NoSuchKey가 예외 클래스로 안 잡히는 경우(moto)도 있어서 폴백
        if "NoSuchKey" in str(e) or "404" in str(e):
            return None
        print(f"[storage] S3 조회 실패: {e}")
        return None


# ──────────────────────────────────────────────────────────────
# 통합 API — 호출 측은 분기 로직 신경 X
# ──────────────────────────────────────────────────────────────

def save_flights(origin: str, destination: str, depart_date: str, flights: list) -> str:
    """
    출발일 기준 분기 후 저장.
    반환: "dynamodb" 또는 "s3" (어디에 저장했는지)
    """
    if is_hot_data(depart_date):
        try:
            _save_to_dynamodb(origin, destination, depart_date, flights)
            return "dynamodb"
        except Exception as e:
            print(f"[storage] DynamoDB 저장 실패(무시): {e}")
            return "error"
    else:
        try:
            _save_to_s3(origin, destination, depart_date, flights)
            return "s3"
        except Exception as e:
            print(f"[storage] S3 저장 실패(무시): {e}")
            return "error"


def load_flights(origin: str, destination: str, depart_date: str) -> Optional[list]:
    """출발일 기준 분기 후 조회. 없으면 None. (호환 유지용)"""
    flights, _ = load_flights_with_source(origin, destination, depart_date)
    return flights


def load_flights_with_source(
    origin: str, destination: str, depart_date: str
) -> tuple[Optional[list], str]:
    """
    출발일 기준 분기 후 조회.
    반환: (flights or None, source 문자열)
      source = "dynamodb" | "s3"   (조회 성공/실패와 무관하게 어느 백엔드를 시도했는지)
    """
    if is_hot_data(depart_date):
        return _load_from_dynamodb(origin, destination, depart_date), "dynamodb"
    else:
        return _load_from_s3(origin, destination, depart_date), "s3"


def get_flight_item(
    origin: str, destination: str, depart_date: str, dep_time: str
) -> Optional[dict]:
    """
    (origin, destination, depart_date, dep_time) 4-tuple로 항공편 단건 조회.
    가격 검증용 — DynamoDB GetItem 직접 조회 (hot data) 또는 S3 리스트 필터 (cold data).
    """
    if is_hot_data(depart_date):
        table = dynamodb.Table(DYNAMODB_TABLE_FLIGHTS)
        try:
            resp = table.get_item(
                Key={
                    "pk": f"{origin}#{destination}",
                    "sk": f"{depart_date}#{dep_time}",
                }
            )
            item = resp.get("Item")
            if not item:
                return None
            item = _from_dynamo(item)
            for meta_key in ("pk", "sk", "depart_date", "dep_time"):
                item.pop(meta_key, None)
            return item
        except Exception as e:
            print(f"[storage] GetItem 실패: {e}")
            return None
    else:
        # cold data: S3에서 전체 리스트 가져와 메모리 필터
        flights = _load_from_s3(origin, destination, depart_date)
        if not flights:
            return None
        for f in flights:
            if _extract_dep_time(f) == dep_time:
                return f
        return None
