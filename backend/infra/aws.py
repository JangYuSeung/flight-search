"""
infra/aws.py — AWS 클라이언트

동작 모드 (환경변수 `DYNAMODB_ENDPOINT` 유무로 자동 결정):

  [모드 A] DYNAMODB_ENDPOINT 비어있음 (기본)
      → 실제 AWS DynamoDB / S3 / ElastiCache for Valkey 사용
      → 자격증명: IRSA / EC2 Instance Profile / AWS_ACCESS_KEY_ID 중 하나

  [모드 B] DYNAMODB_ENDPOINT 설정됨 (예: http://dynamodb-local:8000)
      → DynamoDB Local 컨테이너로 라우팅 (통합 테스트용)
      → 자격증명: 더미값(local/local)도 OK — DynamoDB Local은 인증 검증 안 함
      → Pod 시작 시 테이블 자동 생성 (bootstrap_dynamodb_local_table)

Valkey는 두 모드 모두 동일. VALKEY_HOST 값만 다름:
  - 모드 A: ElastiCache Primary Endpoint
  - 모드 B: 클러스터 내부 Service 이름 (예: valkey)
"""
import os
import boto3
import redis

AWS_REGION = os.getenv("AWS_REGION", "ap-northeast-2")

DYNAMODB_TABLE_FLIGHTS = os.getenv("DYNAMODB_TABLE_FLIGHTS", "flight_prices")
S3_BUCKET_FLIGHTS = os.getenv("S3_BUCKET_FLIGHTS", "cloudtrip-flights-cold")

# 비어있으면 실제 AWS, 값 있으면 DynamoDB Local 컨테이너로 라우팅
DYNAMODB_ENDPOINT = os.getenv("DYNAMODB_ENDPOINT", "").strip()

# ──────────────────────────────────────────────────────────────
# Valkey 클라이언트 (Redis 와이어 프로토콜 호환)
# ──────────────────────────────────────────────────────────────
_redis_client = redis.Redis(
    host=os.getenv("VALKEY_HOST", "localhost"),
    port=int(os.getenv("VALKEY_PORT", "6379")),
    decode_responses=True,
    socket_timeout=2,
    socket_connect_timeout=2,
)

# ──────────────────────────────────────────────────────────────
# boto3 리소스
# DYNAMODB_ENDPOINT 있으면 endpoint_url 주입 (모드 B)
# ──────────────────────────────────────────────────────────────
_dynamo_kwargs: dict = {"region_name": AWS_REGION}
if DYNAMODB_ENDPOINT:
    _dynamo_kwargs["endpoint_url"] = DYNAMODB_ENDPOINT

dynamodb = boto3.resource("dynamodb", **_dynamo_kwargs)
s3 = boto3.client("s3", region_name=AWS_REGION)


def get_redis():
    """앱 전역에서 사용할 Valkey 클라이언트."""
    return _redis_client


def bootstrap_dynamodb_local_table() -> None:
    """
    DynamoDB Local 모드(모드 B)에서만 호출. 테이블 없으면 자동 생성.
    실제 AWS 모드(A)에서는 Terraform / 콘솔이 사전에 테이블을 만들어두므로 호출 안 함.
    """
    if not DYNAMODB_ENDPOINT:
        return

    existing = [t.name for t in dynamodb.tables.all()]
    if DYNAMODB_TABLE_FLIGHTS in existing:
        print(f"[infra] DynamoDB Local 테이블 이미 존재: {DYNAMODB_TABLE_FLIGHTS}")
        return

    dynamodb.create_table(
        TableName=DYNAMODB_TABLE_FLIGHTS,
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    print(f"[infra] DynamoDB Local 테이블 생성 완료: {DYNAMODB_TABLE_FLIGHTS}")
