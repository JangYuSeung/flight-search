"""
infra/aws.py — AWS 클라이언트 (실제 AWS 전용)

환경변수만으로 동작. 실제 AWS DynamoDB / S3 / ElastiCache for Valkey 연결.
자격증명은 EKS IRSA(권장) 또는 EC2 Instance Profile, 또는 AWS_ACCESS_KEY_ID/SECRET 환경변수로 제공.
"""
import os
import boto3
import redis

AWS_REGION = os.getenv("AWS_REGION", "ap-northeast-2")

DYNAMODB_TABLE_FLIGHTS = os.getenv("DYNAMODB_TABLE_FLIGHTS", "flight_prices")
S3_BUCKET_FLIGHTS = os.getenv("S3_BUCKET_FLIGHTS", "cloudtrip-flights-cold")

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
# boto3 리소스 (DynamoDB / S3)
# ──────────────────────────────────────────────────────────────
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
s3 = boto3.client("s3", region_name=AWS_REGION)


def get_redis():
    """앱 전역에서 사용할 Valkey 클라이언트."""
    return _redis_client
