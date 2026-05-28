terraform {
  required_version = ">= 1.5"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.0" }
    random = { source = "hashicorp/random", version = "~> 3.0" }
  }
}

provider "aws" {
  region = var.aws_region
}

# ─────────────────────────────────────────────────────────────
# VPC: default VPC 자동 사용 (subnet_id 지정 시 우선)
# ─────────────────────────────────────────────────────────────
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default_public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

locals {
  subnet_id = var.subnet_id != "" ? var.subnet_id : data.aws_subnets.default_public.ids[0]
}

# 최신 Amazon Linux 2023 AMI
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

data "aws_caller_identity" "current" {}

# ─────────────────────────────────────────────────────────────
# 보안 그룹: SSM 아웃바운드만 (인바운드 0).
# Prometheus UI는 SSM 포트포워딩으로 접근.
# ─────────────────────────────────────────────────────────────
resource "aws_security_group" "test" {
  name_prefix = "metric-test-"
  description = "CloudTrip metric pipeline test: SSM outbound only"
  vpc_id      = data.aws_vpc.default.id

  egress {
    description = "all outbound (Grafana Cloud push, Docker pull, SSM)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = { Name = "cloudtrip-metric-test" }
}

# ─────────────────────────────────────────────────────────────
# IAM: SSM 접속 + CloudWatch custom metric 쓰기
# (dead-man switch Lambda의 PutMetricData 동작을 EC2에서도 검증)
# ─────────────────────────────────────────────────────────────
resource "aws_iam_role" "ec2" {
  name_prefix = "metric-test-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.ec2.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "cw_put_metric" {
  name_prefix = "metric-test-cw-"
  role        = aws_iam_role.ec2.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid    = "PutCustomMetric"
      Effect = "Allow"
      Action = ["cloudwatch:PutMetricData", "cloudwatch:GetMetricData", "cloudwatch:ListMetrics"]
      Resource = "*"
      Condition = {
        StringEquals = { "cloudwatch:namespace" = "cloudtrip/monitoring" }
      }
    }]
  })
}

resource "aws_iam_instance_profile" "ec2" {
  name_prefix = "metric-test-"
  role        = aws_iam_role.ec2.name
}

# ─────────────────────────────────────────────────────────────
# EC2: 부팅 시 Docker + metrics_producer + Alloy + Prometheus 자동 실행
# ─────────────────────────────────────────────────────────────
resource "random_id" "suffix" {
  byte_length = 4
}

resource "aws_instance" "test" {
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = var.instance_type
  subnet_id                   = local.subnet_id
  vpc_security_group_ids      = [aws_security_group.test.id]
  iam_instance_profile        = aws_iam_instance_profile.ec2.name
  associate_public_ip_address = true

  metadata_options {
    http_tokens                 = "required" # IMDSv2 강제
    http_put_response_hop_limit = 2
  }

  user_data_replace_on_change = true
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    producer_b64      = base64encode(file("${path.module}/files/metrics_producer.py"))
    config_alloy_b64  = base64encode(file("${path.module}/files/config.alloy"))
    compose_b64       = base64encode(file("${path.module}/files/docker-compose.yml"))
    prometheus_yml_b64 = base64encode(file("${path.module}/files/prometheus.yml"))

    gc_mimir_url   = var.gc_mimir_url
    gc_mimir_user  = var.gc_mimir_user
    gc_mimir_token = var.gc_mimir_token
  })

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
  }

  tags = {
    Name    = "cloudtrip-metric-test-${random_id.suffix.hex}"
    Project = "cloudtrip"
    Purpose = "metric-pipeline-validation"
  }
}
