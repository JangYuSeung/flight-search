variable "aws_region" {
  type    = string
  default = "ap-south-1"
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}

variable "subnet_id" {
  type        = string
  default     = ""
  description = "특정 서브넷 지정. 빈 값이면 default VPC의 첫 번째 서브넷 자동 사용."
}

# ── Grafana Cloud Mimir ──────────────────────────────────────
variable "gc_mimir_url" {
  type        = string
  description = "Grafana Cloud Mimir remote_write URL (예: https://prometheus-prod-XX-prod-XX.grafana.net/api/prom/push)"
}

variable "gc_mimir_user" {
  type        = string
  description = "Grafana Cloud Mimir 사용자 ID (숫자 문자열)"
}

variable "gc_mimir_token" {
  type        = string
  sensitive   = true
  description = "Grafana Cloud Mimir API 토큰"
}
