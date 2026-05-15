# Redis 클라이언트 + 좌석 동시성 제어 — Phase 4에서 구현.
#
# 좌석 차감 로직:
#   DECR seats:{flightNo}:{depDate}  → 결과 < 0이면 INCR 롤백 + 409 "매진" 반환
#   DynamoDB 조건부 업데이트 (ConditionExpression: seats > :zero) 후 동기화
