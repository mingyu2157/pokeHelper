#!/usr/bin/env bash
#
# 쿠버네티스 노드 준비 — 컨트롤 플레인·워커 공통 (ADR-025 결정 4, ADR-028)
#
# ★ 2026-12-07 운영 노드 두 대(Ubuntu 24.04 arm64, t4g.medium)에 이 판본을 그대로 실행했다.
#   본문은 실행한 그대로이고, 이 머리말 주석만 커밋할 때 더했다.
#
# 실행: SSM Session Manager 로 노드에 접속해 root 로
#   bash node-prep.sh
#
# 이 스크립트가 하는 것 (노드마다 같은 것):
#   1) 커널 모듈(overlay, br_netfilter)·sysctl(ip_forward 등)·swap 끄기
#   2) containerd 설치, cgroup 드라이버를 systemd 로 kubelet 과 맞춤
#   3) kubeadm·kubelet·kubectl 1.36 설치 후 hold — apt upgrade 로 몰래 올라가지 않게
#   4) ECR 자격증명 공급자 — kubelet 이 노드 인스턴스 역할로 ECR 토큰을 받는다 (ADR-028 결정 3)
#
# ★ 이 스크립트가 하지 않는 것 — 노드 역할마다 다르고, 손으로 한 단계다:
#   - 컨트롤 플레인: kubeadm init (파드 CIDR 192.168.0.0/16), Calico 설치, control-plane taint 제거
#   - 워커: kubeadm join
#   join 토큰과 admin.conf 는 어디에도 남기지 않는다 (ADR-025 결정 5).
#
# ★ 다시 돌려도 같은 상태가 되도록 썼지만(덮어쓰기·apt 설치), 재실행은 검증하지 않았다.
#   kubeadm init 이 끝난 노드에서 돌리면 containerd 설정을 다시 쓰고 재시작한다 — 파드가 잠깐 멈춘다.
set -euo pipefail

# 1) 커널 모듈·네트워크 설정 — 파드 트래픽이 iptables 를 거치고 노드가 패킷을 전달하게 한다
cat > /etc/modules-load.d/k8s.conf <<'EOF'
overlay
br_netfilter
EOF
modprobe overlay
modprobe br_netfilter
cat > /etc/sysctl.d/k8s.conf <<'EOF'
net.bridge.bridge-nf-call-iptables  = 1
net.bridge.bridge-nf-call-ip6tables = 1
net.ipv4.ip_forward                 = 1
EOF
sysctl --system >/dev/null
swapoff -a

# 2) containerd — 컨테이너를 실제로 띄우는 엔진. kubelet 과 cgroup 관리 방식(systemd)을 맞춘다
apt-get update -q
apt-get install -y -q containerd apt-transport-https ca-certificates curl gpg
mkdir -p /etc/containerd
containerd config default > /etc/containerd/config.toml
sed -i 's/SystemdCgroup = false/SystemdCgroup = true/' /etc/containerd/config.toml
systemctl restart containerd

# 3) kubeadm·kubelet·kubectl 1.36 — 버전 고정(hold)해서 apt upgrade 로 몰래 올라가지 않게 한다
mkdir -p -m 755 /etc/apt/keyrings
curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.36/deb/Release.key \
  | gpg --dearmor --yes -o /etc/apt/keyrings/kubernetes-apt-keyring.gpg
echo 'deb [signed-by=/etc/apt/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.36/deb/ /' \
  > /etc/apt/sources.list.d/kubernetes.list
apt-get update -q
apt-get install -y -q kubelet kubeadm kubectl
apt-mark hold kubelet kubeadm kubectl

# 4) ECR 자격증명 공급자 (ADR-028 D4) — kubelet 이 ECR 이미지를 받을 때 노드 역할로 토큰을 받는다
BIN_DIR=/usr/local/libexec/kubernetes/credential-providers
mkdir -p "$BIN_DIR" /etc/kubernetes
curl -fsSL -o "$BIN_DIR/ecr-credential-provider" \
  https://artifacts.k8s.io/binaries/cloud-provider-aws/v1.36.2/linux/arm64/ecr-credential-provider-linux-arm64
chmod +x "$BIN_DIR/ecr-credential-provider"
cat > /etc/kubernetes/credential-provider-config.yaml <<'EOF'
apiVersion: kubelet.config.k8s.io/v1
kind: CredentialProviderConfig
providers:
  - name: ecr-credential-provider
    matchImages:
      - "*.dkr.ecr.*.amazonaws.com"
    defaultCacheDuration: "12h"
    apiVersion: credentialprovider.kubelet.k8s.io/v1
EOF
echo "KUBELET_EXTRA_ARGS=\"--image-credential-provider-config=/etc/kubernetes/credential-provider-config.yaml --image-credential-provider-bin-dir=$BIN_DIR\"" \
  > /etc/default/kubelet

echo "=== 준비 끝 ==="
containerd --version
kubeadm version -o short
"$BIN_DIR/ecr-credential-provider" --help >/dev/null 2>&1 && echo "ecr-credential-provider OK"
