FROM python:3.11-slim

WORKDIR /app

# 시스템 의존성 (curl: HEALTHCHECK용, 빌드툴: 일부 wheel 컴파일용)
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
    && rm -rf /var/lib/apt/lists/*

# 의존성 레이어를 먼저 캐싱
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ .

ENV PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PORT=8000

# 비루트 유저로 실행 (EKS PodSecurity baseline 대응)
RUN useradd -m -u 1000 cloudtrip && chown -R cloudtrip:cloudtrip /app
USER cloudtrip

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -sf http://127.0.0.1:${PORT}/health || exit 1

# EKS Pod 진입점. K8s manifest의 env로 VALKEY_HOST, DYNAMODB_TABLE_FLIGHTS, S3_BUCKET_FLIGHTS 등 주입.
# 워커 수는 컨테이너 CPU 요청에 맞춰 ENV로 조절 (UVICORN_WORKERS 기본 2).
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT} --workers ${UVICORN_WORKERS:-2} --proxy-headers"]
