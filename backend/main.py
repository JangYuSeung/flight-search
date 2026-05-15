import sys
import os
import uvicorn

# Windows CP949 인코딩 오류 방지
# PYTHONUTF8=1 은 환경변수라 uvicorn이 spawn하는 자식 워커 프로세스에도 상속됨
os.environ.setdefault("PYTHONUTF8", "1")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

# .env를 가장 먼저 로드해야 USE_LOCAL이 infra/aws.py에 전달됨
load_dotenv()

# infra.aws를 import 하는 순간 moto가 boto3를 가로채므로
# routers/flights.py 보다 먼저 import해야 한다
from infra.aws import bootstrap_local_resources, USE_LOCAL, DYNAMODB_ENDPOINT
from routers import flights


@asynccontextmanager
async def lifespan(_app: FastAPI):  # pyright: ignore[reportUnusedParameter]
    # ── startup ──
    if USE_LOCAL:
        print("[startup] USE_LOCAL=true → moto + fakeredis 모드")
        bootstrap_local_resources()
    elif DYNAMODB_ENDPOINT:
        print(f"[startup] DYNAMODB_ENDPOINT={DYNAMODB_ENDPOINT} → DynamoDB Local 컨테이너 모드")
        bootstrap_local_resources()
    else:
        print("[startup] USE_LOCAL=false → 실제 AWS 리소스 사용")
    yield
    # ── shutdown ── (필요 시 정리 로직 추가)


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
        "mode": "local" if USE_LOCAL else "aws",
    }


if __name__ == "__main__":
    # main은 현재 파일명(main.py)을 의미하며, app은 FastAPI 인스턴스 변수명입니다.
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)