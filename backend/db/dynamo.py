# DynamoDB 클라이언트 래퍼 — Phase 4에서 구현.
#
# 테이블 설계:
#   flight_prices  PK: origin#destination  SK: depart_date#airline  TTL: expires_at
#   flight_seats   PK: flightNo#depDate    fields: seats
#   booking_temp   PK: bookingId            TTL: 10분
#   bookings       PK: bookingId  SK: userId  status: CONFIRMED
