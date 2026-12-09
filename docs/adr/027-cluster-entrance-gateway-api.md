# ADR-027: 클러스터 입구는 Gateway API + Envoy Gateway 로 만들고, ALB 는 앞단에 그대로 둔다

- 상태: 채택 (2026-12-06), 전환 후 ECS 경로 결정 추가 (2026-12-08)
- 관련: Phase 6, 쿠버네티스 이전 1단계-3 (로컬 kind) · 4단계 (운영 클러스터)
- 관련 결정: [ADR-025](025-self-managed-kubernetes.md) ("이 ADR 이 정하지 않은 것" 중 **ALB → 클러스터 연결 방식**을
  이 ADR 이 정한다. 결정 7 의 "ALB 의 경로 분기는 바뀌지 않는다"를 이 ADR 이 고친다),
  [ADR-024](024-browser-api-same-origin.md) (같은 오리진 경로 분기), [ADR-020](020-production-topology.md) (ALB·ACM 구성)

## 맥락

지금 `/api/*`·`/health` 는 백엔드로, 나머지는 프론트로 가르는 일을 **ALB 리스너 규칙**이 한다
(`infra/terraform/alb.tf`). 프론트는 API 주소를 비워서 빌드하고, 브라우저가 **같은 오리진의
상대 경로**를 부른다 (ADR-024). 그래서 경로를 갈라주는 입구가 없으면 브라우저의 `/api/...`
요청이 프론트로 가서 404 가 된다.

로컬 kind 클러스터(1단계)에는 ALB 가 없다. 2026-12-06 kind 에 프론트를 올리고 Service 로
직접 포트포워딩해 보면, 서버 컴포넌트(SSR)는 클러스터 안 이름 `backend:8000` 으로 데이터를
받아 화면을 그리지만 브라우저가 직접 부르는 요청은 실패한다. **클러스터 안에도 경로 분기가
필요하다.**

이 시점에 확인한 사실 (2026-12-06 웹 검색):

- **ingress-nginx 는 은퇴했다.** 2025-11 쿠버네티스 SIG Network 와 보안대응위원회가 은퇴를
  발표했고, 2026-01 운영위원회·보안대응위원회 성명으로 재확인했다. 발표대로라면 2026-03 부터
  릴리스·버그 수정·보안 패치가 없다. 공식 권장 이전 경로는 Gateway API 다.
  2026-03 이후의 실제 상태를 다룬 자료는 찾지 못했다 — 위 내용은 발표 기준이다.
- **Gateway API** 는 v1.5(2026-02)까지 나왔다.
- **Envoy Gateway** 최신은 v1.10.0(2026-11-05)이다. 공식 호환표상 쿠버네티스 v1.34~v1.37 에서
  시험됐고 Gateway API v1.6.1 을 포함한다. 로컬 kind(v1.36)와 업그레이드 연습 목표(v1.37)가
  둘 다 범위 안이다.
- **AWS Load Balancer Controller** 는 2026-03 Gateway API 지원이 GA 가 됐다. 찾은 설정 자료는
  전부 EKS 기준이었다.

## 선택지

| | **A. Gateway API + Envoy Gateway** | B. Gateway API + AWS LB Controller | C. Ingress + ingress-nginx | D. Ingress + 다른 컨트롤러 |
|---|---|---|---|---|
| 로컬 kind | 동작 | 동작하지 않는다 (AWS 가 없다) → 로컬은 다른 구현이 필요 | 동작 | 동작 |
| 운영 | Terraform 의 ALB 가 앞에 서고, 노드의 NodePort 로 전부 넘긴다 | 컨트롤러가 ALB 를 직접 만든다 | A 와 같다 | A 와 같다 |
| 상태 | 현행 표준 | 현행 표준 | **은퇴** | API 는 동결, 컨트롤러는 유지 |
| 로컬·운영 구성 | 같다 | 다르다 | 같다 | 같다 |
| 대가 | 노드 위에 Envoy 파드가 더 뜬다 (메모리) | 클러스터에 AWS 권한이 들어간다 | 보안 패치 없음 | 은퇴가 예고된 API 위에 새로 짓는다 |

### A안의 장단점

- 장점: kind 에서 연습한 입구가 그대로 운영 입구가 된다. ALB·ACM 인증서·도메인은 Terraform 에
  남아 지금 구성(ADR-020)을 크게 바꾸지 않는다. 현행 표준(Gateway·HTTPRoute)을 다룬다.
- 단점: t4g.medium(4GB) 노드에 Envoy 컨트롤러와 프록시 파드가 올라간다. 요청이
  ALB → NodePort → Envoy → 파드로 한 단계 더 거친다. ALB 헬스체크가 앱이 아니라 입구를 보게 된다.

### B안의 장단점

- 장점: 중간 단계가 없다. ALB 대상 그룹을 컨트롤러가 관리한다.
- 단점: 로컬과 운영의 입구가 달라 로컬 검증이 운영 입구를 검증하지 못한다. 직접 구성한
  클러스터에서는 노드에 AWS 권한을 줘야 하고, Pod IP 가 VPC 에서 라우팅되지 않는 CNI 를 쓰면
  쓸 수 있는 대상 방식이 제한된다고 알고 있다 (문서로 확인하지 않았다).

## 결정

**A안.**

1. 클러스터 입구는 **Gateway API** 로 쓴다. 구현체는 **Envoy Gateway v1.10.0** 을 Helm 차트로
   설치한다 (ADR-026: 남이 만든 소프트웨어는 Helm).
2. 경로 분기는 **HTTPRoute** 가 한다. `/api` 아래와 `/health` 는 백엔드, 나머지는 프론트.
   `/metrics` 는 지금처럼 라우팅하지 않는다.
3. 프록시 Service 는 **NodePort** 로 둔다. kind 에는 LoadBalancer 구현이 없고, 운영에서는 ALB 가
   이 NodePort 를 대상으로 삼는다.
4. 운영 ALB 는 Terraform 에 남는다. 4단계에서 리스너 규칙을 "전부 클러스터로"로 바꾼다 —
   **ADR-025 결정 7 의 "ALB 의 `/api/*`·`/health` 경로 분기는 바뀌지 않는다"는 이 ADR 로 바뀐다.**
   경로 분기의 위치가 ALB 에서 클러스터 안 HTTPRoute 로 옮겨 간다.

역할 분담:

```
인터넷 ─ ALB (Terraform: TLS 종료 · 도메인 · HTTP→HTTPS)
          └→ 노드 NodePort ─ Envoy (Gateway) ─ HTTPRoute
                                                ├ /api/* · /health → Service backend:8000
                                                └ 나머지          → Service frontend:3000
```

### 추가 결정 (2026-12-08): 전환 뒤 ECS 로 가는 길을 남긴다

결정 4 대로 기본 동작을 쿠버네티스 대상 그룹으로 바꾸면, 기존 backend 규칙(`/api/*`·`/health` → ECS,
우선순위 100)이 남아 있는 한 **API 는 계속 ECS 로 간다.** 이 규칙을 어떻게 할지 정해야 했다.

| 안 | 내용 |
|---|---|
| **역방향 미리보기** | backend 규칙에 `X-Pokehelper-Cluster: ecs` 헤더 조건을 AND 로 더하고, 같은 헤더의 프론트 규칙(`ecs_preview_frontend`, 우선순위 300 — grafana 200 뒤)을 더한다. 전환 전 k8s 미리보기 규칙은 지운다 |
| 단순 삭제 | backend 규칙과 미리보기 규칙을 지운다 |

**결정: 역방향 미리보기.** ECS 를 며칠 남기는 목적(ADR-025 결정 6-5)이 롤백인데, 롤백하기 전에
"ECS 가 아직 멀쩡한가"를 실제 도메인·인증서로 확인할 수 있다. ECS 서비스가 붙은 대상 그룹 두 개도
리스너에 붙은 채로 남는다 — 떨어진 상태에서 ECS 가 태스크를 교체할 때 어떻게 되는지 확인하지 않은 채로
두지 않았다. 헤더 없는 규칙이 grafana 하나뿐이라는 것을 부정 테스트로 고정했다
(`test_terraform_alb.py::TestRoutingMatchesTheTopology::test_only_grafana_is_reachable_without_the_header`).

### 이 ADR 이 정하지 않은 것

- 운영 NodePort 번호 고정 방식과 ALB 대상 그룹·헬스체크 경로 (4단계)
- `/grafana` 경로 — 운영 클러스터에 관측 스택을 올릴 때 정한다
- TLS 를 클러스터 안까지 끌고 올지 (지금은 ALB 에서 끝낸다)

## 근거

"A안으로 가고" — 이유를 따로 덧붙이지 않았다. Claude 추천안(A안)과 같은 선택이다.

- **추가 결정 (전환 뒤 ECS 경로)** — "ecs의 상태를 계속 확인할 수 있도록 추천안으로 가자".

## 포기한 것

- **중간 단계 없는 경로.** ALB 가 파드로 바로 보내는 구성보다 한 단계 길다.
- **노드 메모리 일부.** Envoy 파드가 앱과 같은 노드 자원을 나눠 쓴다.
- **AWS 관리형 컨트롤러 경험.** ALB 를 쿠버네티스 리소스로 다루는 방식(B안)은 해 보지 않는다.
- **ALB 리스너 규칙의 가시성.** 경로 분기를 AWS 콘솔이 아니라 클러스터의 HTTPRoute 에서 봐야 한다.

## 되돌리는 조건

- **Envoy 파드 때문에 노드 메모리가 모자라 앱 파드가 밀려나면** 프록시 복제 수·자원 요청부터
  줄이고, 그래도 안 되면 ALB 경로 분기로 되돌린다 (HTTPRoute 를 지우고 ALB 규칙 두 개를
  NodePort 두 개로 향하게 한다).
- **Envoy Gateway 가 쿠버네티스 업그레이드를 따라오지 못하면** (호환표에 다음 마이너가 오래
  빠져 있으면) 다른 Gateway API 구현체로 바꾼다. HTTPRoute 는 표준이라 GatewayClass 만 바뀐다.
- **로컬과 운영의 입구를 같게 둘 이유가 사라지면** (로컬 kind 를 더 쓰지 않게 되면) B안을 다시 본다.

## 결과

2026-12-07 ~ 12-08, 운영 전환까지.

- **NodePort 고정** — EnvoyProxy 리소스의 Service 패치(StrategicMerge)로 `80:30080` 에 고정했다. ALB 대상
  그룹(인스턴스 대상, 헬스체크 `/health`)이 두 노드 모두 healthy 가 됐다. 포트 번호는 Terraform 의
  `local.gateway_node_port` 한 곳에서 대상 그룹·대상 등록·보안그룹이 함께 읽는다.
- **헤더 미리보기로 전환 전 검증** — 우선순위 50 규칙으로 `X-Pokehelper-Cluster: k8s` 요청만 클러스터로
  보내 실제 도메인·인증서 경로를 확인했다. 처음에는 응답의 `server` 헤더로 어느 쪽이 응답했는지 보려 했는데
  **둘 다 `uvicorn` 이었다** — Envoy Gateway 는 업스트림의 `server` 헤더를 바꾸지 않는다. 고유한
  User-Agent 를 붙여 보내고 Envoy access log 에서 그 문자열을 세는 것으로 바꿨다.
- **전환 (2026-12-08)** — Terraform 한 번의 apply(1 추가 · 3 변경 · 1 삭제)로 기본 동작을 바꿨다.
  직후 헤더 없는 `/health`·`/` 와 `ecs` 헤더의 `/health`·`/` 가 모두 200 이었고, Envoy 로그에는
  헤더 없는 요청 2건만 잡혔다. 이 확인에서 한 번 헛짚었다 — `kubectl logs -l` 은 파드당 최근 10줄만
  주는데 ALB 헬스체크가 그 10줄을 채워 0건으로 보였다 (JOURNAL 2026-12-08).
- **X-Forwarded-For** — Envoy 가 ALB 의 주소를 XFF 끝에 덧붙인다. 앱은 맨 왼쪽 값을 쓰므로 동작은 ECS 와
  같다. 다만 이 과정에서 **ECS 때부터 있던 문제**를 봤다: ALB 의 XFF 처리가 기본값 `append` 라 클라이언트가
  보낸 XFF 가 맨 왼쪽에 남고, 요청 제한 키를 클라이언트가 고를 수 있다. 전환과 무관해 따로 다룬다.

<!-- 아직 채울 것:
     - Envoy 파드의 실제 메모리 사용량 (예약값 축소 여부 판단)
     - 응답 지연이 체감될 만큼 늘었는가 (측정 전) -->
