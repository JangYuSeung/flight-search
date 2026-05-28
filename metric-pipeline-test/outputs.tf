output "instance_id" {
  value       = aws_instance.test.id
  description = "EC2 인스턴스 ID (SSM 접속에 사용)"
}

output "ssm_session" {
  value       = "aws ssm start-session --target ${aws_instance.test.id} --region ${var.aws_region}"
  description = "SSM 쉘 접속 명령"
}

output "ssm_prometheus_forward" {
  value = join(" ", [
    "aws ssm start-session",
    "--target ${aws_instance.test.id}",
    "--region ${var.aws_region}",
    "--document-name AWS-StartPortForwardingSession",
    "--parameters '{\"portNumber\":[\"9090\"],\"localPortNumber\":[\"9090\"]}'",
  ])
  description = "로컬 포트포워딩 — http://localhost:9090 으로 Prometheus UI 접근 (relabeling 전 원본 메트릭 확인)"
}

output "grafana_mimir_query" {
  value       = "{job=\"cloudtrip-metric-test\"}"
  description = "Grafana Cloud Explore > Mimir(Prometheus) 에서 이 쿼리로 검증. user_id/request_id/trace_id/session_id 라벨이 없으면 cardinality relabeling 성공"
}

output "success_criteria" {
  value = <<-EOT
  ─── 성공 기준 ───────────────────────────────────────────
  1. Alloy 시작 정상:
       docker compose logs alloy | grep -i error  → 출력 없어야 함

  2. 메트릭 수집 중:
       docker compose logs alloy | grep "remote_write"  → 성공 로그 확인

  3. Cardinality 라벨 제거 (핵심 검증):
       - 로컬 Prometheus(localhost:9090): cloudtrip_test_requests_total 에 user_id, request_id 라벨 있음 (원본)
       - Grafana Cloud Mimir: 동일 메트릭에 user_id, request_id, trace_id, session_id 라벨 없음 (relabeling 후)

  4. 안전한 라벨 보존:
       - cloudtrip_test_searches_total{endpoint="/flights/search"} 는 Mimir에 endpoint 라벨이 남아있어야 함
  ────────────────────────────────────────────────────────
  EOT
  description = "파이프라인 검증 절차 요약"
}
