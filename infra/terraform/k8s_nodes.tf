############################################################
# 쿠버네티스 노드 — kubeadm 자체 구성 (ADR-025, ADR-028)
#
# 컨트롤 플레인 1 + 워커 1. 컨트롤 플레인 taint 를 풀어 둘 다 워크로드를 받는다.
# 이 파일은 "땅과 울타리와 출입증"까지만 만든다. 쿠버네티스 설치는 노드 위에서
# 손으로 한다 (user_data 로 숨기지 않는다 — 무엇을 했는지 보이게).
#
# ★ 관리 접속은 SSM Session Manager 하나뿐이다. SSH(22)·API(6443) 인바운드를
#   열지 않는다. kubectl 은 SSM 포트포워딩으로 6443 에 붙는다.
############################################################

data "aws_ssm_parameter" "ubuntu_arm64" {
  # Canonical 이 공개하는 최신 Ubuntu 24.04 arm64 AMI ID.
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id"
}

locals {
  k8s_nodes = {
    control = { az_index = 0, role = "control-plane" }
    worker  = { az_index = 1, role = "worker" }
  }

  # Envoy Gateway 의 NodePort. ALB 대상 그룹이 이 포트를 본다 (ADR-027).
  # 쿠버네티스 쪽 Service 에도 같은 값을 고정한다 — 자동 할당이면 재생성 때 바뀐다.
  gateway_node_port = 30080
}

resource "aws_instance" "k8s" {
  for_each = local.k8s_nodes

  # SSM 파라미터 값은 기본이 sensitive 라 plan 에서 가려진다. AMI ID 는 비밀이
  # 아니므로 insecure_value 로 읽어 plan 에 보이게 한다.
  ami           = data.aws_ssm_parameter.ubuntu_arm64.insecure_value
  instance_type = var.node_instance_type

  subnet_id                   = aws_subnet.public[local.azs[each.value.az_index]].id
  associate_public_ip_address = true # NAT 가 없다 — 이미지 pull·apt 가 이 경로로 나간다
  vpc_security_group_ids      = [aws_security_group.nodes.id]
  iam_instance_profile        = aws_iam_instance_profile.k8s_node.name

  # ★ IMDSv2 필수 + hop limit 1 ★
  # 파드에서 나가는 요청은 노드 네트워크 스택을 한 홉 더 거친다. hop 1 이면
  # 노드 자신(kubelet·SSM 에이전트)만 자격증명을 받고 **파드는 못 받는다.**
  # 노드 역할에 ECR 권한이 있어도 파드가 그걸 빌려 쓰지 못하게 하는 장치다.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.node_root_volume_gb
    encrypted   = true
  }

  # 새 AMI 가 나올 때마다 노드가 교체되면 클러스터가 날아간다.
  # OS 갱신은 노드 위에서 apt 로 한다.
  lifecycle {
    ignore_changes = [ami]
  }

  tags = { Name = "${local.name}-k8s-${each.key}", Role = each.value.role }
}

############################################################
# 보안그룹
############################################################

resource "aws_security_group" "nodes" {
  name        = "${local.name}-k8s-nodes"
  description = "Kubernetes nodes. Public IP attached, but inbound only from the ALB and each other."
  vpc_id      = aws_vpc.main.id

  tags = { Name = "${local.name}-k8s-nodes", Exposure = "alb-only" }
}

resource "aws_vpc_security_group_ingress_rule" "nodes_from_alb_gateway" {
  security_group_id            = aws_security_group.nodes.id
  description                  = "ALB to Envoy Gateway NodePort"
  referenced_security_group_id = aws_security_group.alb.id
  from_port                    = local.gateway_node_port
  to_port                      = local.gateway_node_port
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "nodes_from_nodes" {
  # kubelet(10250), API(6443), etcd, Calico VXLAN(UDP 4789), NodePort 전부.
  # 두 대가 한 클러스터라 포트를 하나씩 나열하면 빠뜨린 하나가 장애가 된다.
  security_group_id            = aws_security_group.nodes.id
  description                  = "Node to node (kubelet, API server, Calico VXLAN)"
  referenced_security_group_id = aws_security_group.nodes.id
  ip_protocol                  = "-1"
}

resource "aws_vpc_security_group_egress_rule" "nodes_all" {
  security_group_id = aws_security_group.nodes.id
  description       = "Nodes to anywhere (ECR, SSM, apt, GitHub, external API)"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "alb_to_nodes" {
  security_group_id            = aws_security_group.alb.id
  description                  = "ALB to Envoy Gateway NodePort"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = local.gateway_node_port
  to_port                      = local.gateway_node_port
  ip_protocol                  = "tcp"
}

# Calico 는 파드가 VPC 밖(=노드 밖)으로 나갈 때 노드 IP 로 SNAT 한다.
# 그래서 RDS·Redis 에서 보이는 출처는 파드가 아니라 노드 보안그룹이다.
resource "aws_vpc_security_group_ingress_rule" "rds_from_nodes" {
  security_group_id            = aws_security_group.rds.id
  description                  = "Kubernetes nodes to PostgreSQL"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
}

resource "aws_vpc_security_group_ingress_rule" "cache_from_nodes" {
  security_group_id            = aws_security_group.cache.id
  description                  = "Kubernetes nodes to Redis"
  referenced_security_group_id = aws_security_group.nodes.id
  from_port                    = 6379
  to_port                      = 6379
  ip_protocol                  = "tcp"
}

############################################################
# IAM — 노드 역할
#
# 관리형 정책(AmazonSSMManagedInstanceCore 등)을 붙이지 않는다 (ADR-021).
# 필요한 것은 두 가지뿐이다:
#   1) kubelet 의 ecr-credential-provider 가 이미지를 pull (ADR-028 D4)
#   2) SSM 에이전트가 등록되고 세션을 연다
# 시크릿은 노드가 읽지 않는다 — 내 PC 의 스크립트가 읽어 kubectl 로 넣는다 (D3).
############################################################

data "aws_iam_policy_document" "ec2_trust" {
  statement {
    sid     = "EC2Assume"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }

    # ★ 여기에는 aws:SourceAccount 조건을 걸지 않는다 ★
    # 인스턴스 프로필 역할은 EC2 서비스가 이 키를 채워 주지 않아, 걸면 노드가
    # 자격증명을 못 받는다. 혼동된 대리인 경로도 성립하지 않는다 — 역할을
    # 인스턴스에 붙이려면 **우리 계정 안에서** iam:PassRole 이 있어야 한다.
  }
}

resource "aws_iam_role" "k8s_node" {
  name               = "${local.name}-k8s-node"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json

  tags = { Name = "${local.name}-k8s-node" }
}

data "aws_iam_policy_document" "k8s_node" {
  statement {
    sid = "ECRAuthToken"
    # 레지스트리 전체에 대한 호출이라 자원을 적을 수 없다 (ecs_execution 과 같은 이유).
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid = "ECRPullOurImagesOnly"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:GetDownloadUrlForLayer",
      "ecr:BatchGetImage",
    ]
    resources = [for repo in aws_ecr_repository.app : repo.arn]
  }

  statement {
    sid = "SSMAgentRegister"
    # 에이전트가 "나 살아 있다"를 보고하는 호출. 우리 계정의 인스턴스로 좁힌다.
    actions   = ["ssm:UpdateInstanceInformation"]
    resources = ["arn:aws:ec2:${var.region}:${data.aws_caller_identity.current.account_id}:instance/*"]
  }

  statement {
    sid = "SSMSessionChannel"
    # ssmmessages 는 자원 수준 권한이 없다 (ecs_task 의 ECSExecSession 과 같은 이유).
    actions = [
      "ssmmessages:CreateControlChannel",
      "ssmmessages:CreateDataChannel",
      "ssmmessages:OpenControlChannel",
      "ssmmessages:OpenDataChannel",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "k8s_node" {
  name   = "${local.name}-k8s-node"
  role   = aws_iam_role.k8s_node.id
  policy = data.aws_iam_policy_document.k8s_node.json
}

resource "aws_iam_instance_profile" "k8s_node" {
  name = "${local.name}-k8s-node"
  role = aws_iam_role.k8s_node.name
}

############################################################
# 출력 — SSM 접속에 쓴다
############################################################

output "k8s_node_instance_ids" {
  description = "SSM start-session 대상."
  value       = { for key, node in aws_instance.k8s : key => node.id }
}

output "k8s_node_private_ips" {
  description = "kubeadm join·ALB 대상 그룹 등록에 쓴다."
  value       = { for key, node in aws_instance.k8s : key => node.private_ip }
}