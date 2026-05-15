"""
infra/aws.py — AWS 클라이언트 + 로컬/운영 분기

USE_LOCAL=true                       → moto(인메모리 mock) + fakeredis
USE_LOCAL=false + DYNAMODB_ENDPOINT  → DynamoDB Local 컨테이너 + Valkey 컨테이너
USE_LOCAL=false                      → 실제 AWS DynamoDB / S3 / ElastiCache for Valkey

이 모듈을 import 하는 시점에 mock_aws()가 start되므로,
앱 어디서든 boto3.resource(...)를 호출하면 자동으로 인메모리로 동작한다.
"""
import os
import boto3

USE_LOCAL = os.getenv("USE_LOCAL", "true").lower() == "true"
AWS_REGION = os.getenv("AWS_REGION", "ap-northeast-2")
DYNAMODB_ENDPOINT = os.getenv("DYNAMODB_ENDPOINT")  # 예: http://dynamodb-local:8000

DYNAMODB_TABLE_FLIGHTS = os.getenv("DYNAMODB_TABLE_FLIGHTS", "flight_prices")
S3_BUCKET_FLIGHTS = os.getenv("S3_BUCKET_FLIGHTS", "cloudtrip-flights-cold")

# ──────────────────────────────────────────────────────────────
# 모드별 클라이언트 초기화
# ──────────────────────────────────────────────────────────────
if USE_LOCAL:
    # moto는 import 시점에 boto3 호출을 가로채야 하므로 가장 먼저 실행
    from moto import mock_aws
    _mock = mock_aws()
    _mock.start()

    # boto3에 더미 자격증명 주입 (없으면 NoCredentialsError 발생)
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "local-dummy")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local-dummy")

    import fakeredis
    _redis_client = fakeredis.FakeRedis(decode_responses=True)
else:
    import redis
    _redis_client = redis.Redis(
        host=os.getenv("VALKEY_HOST", "localhost"),
        port=int(os.getenv("VALKEY_PORT", "6379")),
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
    )

# ──────────────────────────────────────────────────────────────
# boto3 리소스
# DYNAMODB_ENDPOINT가 있으면 DynamoDB Local 컨테이너로 라우팅
# ──────────────────────────────────────────────────────────────
_dynamo_kwargs: dict = {"region_name": AWS_REGION}
if DYNAMODB_ENDPOINT:
    _dynamo_kwargs["endpoint_url"] = DYNAMODB_ENDPOINT

dynamodb = boto3.resource("dynamodb", **_dynamo_kwargs)
s3 = boto3.client("s3", region_name=AWS_REGION)


def get_redis():
    """앱 전역에서 사용할 Redis/Valkey 클라이언트."""
    return _redis_client


def bootstrap_local_resources():
    """
    moto 모드(USE_LOCAL=true) 또는 컨테이너 모드(DYNAMODB_ENDPOINT 설정 시) 앱 시작 시 호출.
    DynamoDB 테이블을 자동 생성한다.
    S3 버킷은 moto 모드에서만 생성 (컨테이너 모드에서 S3는 콜드 데이터용이라 로컬 테스트 범위 밖).
    운영 환경에서는 Terraform이 이미 생성해두므로 호출 안 함.
    """
    if not USE_LOCAL and not DYNAMODB_ENDPOINT:
        return

    # DynamoDB 테이블 생성
    existing_tables = [t.name for t in dynamodb.tables.all()]
    if DYNAMODB_TABLE_FLIGHTS not in existing_tables:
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
        print(f"[infra] DynamoDB 테이블 생성: {DYNAMODB_TABLE_FLIGHTS}")

    # S3 버킷은 moto 모드에서만 생성
    if not USE_LOCAL:
        return

    try:
        s3.head_bucket(Bucket=S3_BUCKET_FLIGHTS)
    except Exception:
        if AWS_REGION == "us-east-1":
            s3.create_bucket(Bucket=S3_BUCKET_FLIGHTS)
        else:
            s3.create_bucket(
                Bucket=S3_BUCKET_FLIGHTS,
                CreateBucketConfiguration={"LocationConstraint": AWS_REGION},
            )
        print(f"[infra] S3 버킷 생성: {S3_BUCKET_FLIGHTS}")
