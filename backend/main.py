import sys
import os
import uvicorn

# Windows CP949 인코딩 오류 방지 (Windows EC2 또는 dev 환경 대비)
os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

load_dotenv()

# infra.aws를 routers보다 먼저 import해야 boto3 클라이언트가 환경변수 기준으로 초기화됨
from infra.aws import bootstrap_dynamodb_local_table, DYNAMODB_ENDPOINT
from routers import flights


@asynccontextmanager
async def lifespan(_app: FastAPI):  # pyright: ignore[reportUnusedParameter]
    # ── startup ──
    if DYNAMODB_ENDPOINT:
        print(f"[startup] DYNAMODB_ENDPOINT={DYNAMODB_ENDPOINT} → DynamoDB Local 모드")
        bootstrap_dynamodb_local_table()
    else:
        print("[startup] 실제 AWS DynamoDB 사용")
    yield
    # ── shutdown ──


app = FastAPI(
    title="CloudTrip 항공 검색 서비스 API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(flights.router)
# booking 라우터는 예약+결제 서비스(예찬님 담당)로 이관됨
# 참고용 구현은 backend/routers/_booking_reference.py 에 보존


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "cloudtrip-flight-search",
        "mode": "dynamodb_local" if DYNAMODB_ENDPOINT else "aws",
    }


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
