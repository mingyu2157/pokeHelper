# ADR-028: 운영 클러스터 세부 — CNI 는 Calico, 시크릿은 스크립트, ECR 은 kubelet 자격증명 공급자, 정기 작업은 CronJob

- 상태: 채택 (2026-12-07), 결정 5 추가 (2026-12-08), 결정 6 추가 (2026-12-09)
- 관련: Phase 6, 쿠버네티스 이전 — 노드 구성(C) · 앱 배포(D) · 정기 작업(F)
- 관련 결정: [ADR-025](025-self-managed-kubernetes.md) ("이 ADR 이 정하지 않은 것" 중 CNI·파드 CIDR,
  시크릿 전달, ECR 인증을 이 ADR 이 정한다), [ADR-022](022-secret-storage.md) (Secrets Manager 시크릿 1개),
  [ADR-014](014-restore-rehearsal.md) (PITR 리허설), [ADR-020](020-production-topology.md) (VPC `10.0.0.0/16`)

## 맥락

ECS Fargate 에서는 AWS 가 대신 하던 네 가지를 직접 정해야 한다.

| 무엇 | ECS 에서는 | 클러스터에서는 |
|---|---|---|
| 파드 네트워크 | Fargate 가 태스크마다 VPC IP 를 줬다 | 쿠버네티스는 파드 네트워크를 **직접 만들지 않는다.** CNI 플러그인이 파드 IP 를 주고 노드 사이를 잇는다 |
| 시크릿 | 태스크 정의의 `secrets` 가 Secrets Manager 를 읽었다 | 파드는 쿠버네티스 Secret 을 읽는다. 누군가 옮겨 넣어야 한다 |
| ECR 이미지 받기 | 태스크 실행 역할이 자동 인증했다 | kubelet 이 ECR 토큰(12시간 만료)을 받아야 한다 |
| 06:00 수집 | EventBridge Scheduler → ECS 태스크 (`scheduler.tf`) | 클러스터 안에서 돌릴지, 밖에서 부를지 정해야 한다 |

로컬 kind 는 CNI(kindnet)를 알아서 깔아 줘서 지금까지 이 결정이 드러나지 않았다.

## 선택지와 결정

### 1. CNI

| 안 | 장점 | 단점 |
|---|---|---|
| **Calico** | kubeadm 문서의 표준 경로. NetworkPolicy(파드 사이 방화벽) 지원. 자료가 가장 많다 | Cilium 보다 기능이 적다 |
| Cilium | eBPF 기반, 관측 도구(Hubble) | 메모리를 더 쓴다 (노드 4GB). 학습 범위가 넓어진다 |
| Flannel | 가장 단순 | NetworkPolicy 가 없다 |

**결정: Calico.** 세부:
- 파드 CIDR `192.168.0.0/16` (Calico 기본값). VPC `10.0.0.0/16` 과 겹치지 않는다.
- 서비스 CIDR 은 kubeadm 기본 `10.96.0.0/12` (10.96~10.111). VPC 와 겹치지 않는다.
- 노드 사이 캡슐화는 **VXLAN** (UDP 4789). BGP 를 쓰지 않아 설정이 단순하고, 보안그룹에
  노드끼리 UDP 4789 하나를 열면 된다. 버전은 설치 시점에 고정해 기록한다.

### 2. 시크릿 전달

| 안 | 장점 | 단점 |
|---|---|---|
| **스크립트** — Secrets Manager 값을 읽어 `kubectl create secret` | 오늘 바로 된다. 새 컴포넌트 없음 | 값이 바뀌면 사람이 다시 돌린다. 클러스터에 값이 복사본으로 남는다 |
| External Secrets Operator | Secrets Manager 를 원본으로 계속 맞춘다. GitOps 에 맞다 | 설치·IAM 설계가 하나 더. 노드 메모리 |
| Sealed Secrets | 암호화한 값을 Git 에 둔다 | Secrets Manager(ADR-022)와 원본이 둘이 된다 |

**결정: 스크립트.** 스크립트는 deploy 저장소에 두되 **값은 어디에도 쓰지 않는다** (실행할 때 읽어서 바로 넘긴다).

### 3. ECR 인증

| 안 | 장점 | 단점 |
|---|---|---|
| **kubelet 이미지 자격증명 공급자** (`ecr-credential-provider`) + 노드 인스턴스 역할 | kubelet 이 필요할 때마다 토큰을 받는다. 사람이 갱신하지 않는다 | 노드마다 바이너리·kubelet 설정을 깐다 |
| `imagePullSecret` + 갱신 CronJob | 노드를 건드리지 않는다 | 갱신이 멈추면 12시간 뒤 배포가 실패한다. 갱신 잡에 AWS 권한이 필요하다 |
| 수동 `imagePullSecret` | 가장 단순 | 12시간마다 사람이 갱신 |

**결정: kubelet 이미지 자격증명 공급자.** 인스턴스 역할에는 ECR 읽기 권한만 준다.

### 4. 정기 작업

| 안 | 장점 | 단점 |
|---|---|---|
| **쿠버네티스 CronJob** | 앱과 같은 곳에서 같은 이미지·설정·시크릿으로 돈다. Git 에 매니페스트로 남는다 | 클러스터가 죽으면 같이 멈춘다 |
| EventBridge 유지 + 클러스터 호출 | 클러스터 밖의 시계 | 클러스터에 외부 실행 경로를 열어야 한다 |

**결정: 06:00 수집은 CronJob.** 전환할 때 EventBridge 스케줄은 끈다 — 두 곳에서 돌면 수집이 두 번 돈다.
PITR 리허설은 원래 사람이 실행하는 검증이라(ADR-014) **CronJob 이 아니라 수동 Job** 으로 옮긴다.

### 5. 배포 전 스키마 적용·시드 적재 (2026-12-08 추가)

ECS 에서는 README 절차대로 사람이 `aws ecs run-task` 로 migrate 태스크(`alembic upgrade head`, 이어서
`--overrides` 로 `python -m scripts.load_seed_to_db`)를 **새 이미지 배포 전에** 돌렸다. 첫 운영 릴리스
(도구 한글명, 이미지 `5ebcfdae4a14`)에서 이 순서가 중요했다 — 새 수집 코드는 도구 한글명을 검증하므로
시드보다 먼저 투입되면 스냅샷을 활성화하지 않는다 (fail-closed).

| 안 | 장점 | 단점 |
|---|---|---|
| **Argo CD PreSync 훅 Job** — prod overlay 에 Job 을 두고 `argocd.argoproj.io/hook: PreSync` | 순서가 Git 에 고정된다. Job 이 실패하면 sync 가 멈추고 옛 버전이 그대로 돈다. 이미지 태그를 Kustomize 가 앱과 같은 값으로 넣는다 | 변경이 있는 모든 sync 마다 돈다 (CronJob 설정만 바꿔도). 두 명령 모두 멱등이라 결과는 같지만 sync 가 길어진다 |
| 수동 Job | 단순하다. 언제 돌지 사람이 정한다 | ECS 때처럼 사람이 순서를 기억해야 한다. 빠뜨리면 위의 fail-closed 가 그대로 터진다 |

**결정: PreSync 훅 Job (`db-migrate`).** 세부:
- `command`: `alembic upgrade head && python -m scripts.load_seed_to_db` — ECS migrate 태스크의 두 명령을 순서대로 묶었다.
- `envFrom` 은 **`migrate-secrets` 하나뿐**이다. alembic 은 `MIGRATION_DATABASE_URL`, 시드는 `DATABASE_URL` 을 읽는다.
  `backend-config` 는 일부러 참조하지 않는다 — 이름에 내용 해시가 붙는 ConfigMap 이라 PreSync 시점에는
  새 이름이 아직 없을 수 있다. 운영 설정 검사(`assert_production_ready`)는 `app/main.py` 에서만 돌아
  이 Job 에는 필요 없다.
- `hook-delete-policy: BeforeHookCreation`, `backoffLimit: 0`, `activeDeadlineSeconds: 600`.

### 6. DR 리허설에서 클러스터가 맡는 범위 (2026-12-09 추가)

이 ADR 은 처음에 "PITR 리허설 Job 의 AWS 권한"을 정하지 않은 것으로 남겼다. RDS 복원 권한을 노드
인스턴스 역할에 주면 **모든 파드**가 그 권한을 갖기 때문이다. ECS 를 철거하려면 리허설의 4층 비교
단계(`infra/terraform/README.md` 5-G ⑤)를 먼저 옮겨야 했다 — 그 단계만 ECS migrate 태스크를
`run-task --overrides` 로 빌려 돌고 있었다.

ECS 때도 리허설은 이미 둘로 나뉘어 있었다. 복원·대기·삭제(AWS API)는 노트북에서, DB 에 붙는 비교만
ECS 안에서 했다. 비교가 VPC 안에 있어야 하는 이유는 **네트워크**다 — 복원본은 프라이빗 서브넷에 있고
노드 보안그룹만 5432 에 닿는다(`rds_from_nodes`). AWS 권한 때문이 아니었다.

| 안 | 장점 | 단점 |
|---|---|---|
| **A. 쪼개기** — AWS API 단계(②③④⑧)는 노트북, 4층 비교(⑤)만 클러스터 Job | 지금 구조를 그대로 옮긴다. Job 에 AWS 권한이 필요 없어 권한 문제가 생기지 않는다 | 리허설을 클러스터 혼자 끝까지 돌릴 수 없다. 사람이 노트북에서 절반을 한다 |
| B. 리허설 전체를 클러스터에서 | 리허설을 CronJob 으로 자동화할 길이 열린다 | 파드 단위 AWS 권한(IRSA 류)을 직접 구성해야 한다. 범위가 크고, RDS 복원·삭제 권한이 클러스터 안에 생긴다 |

**결정: A (쪼개기).** 세부:
- 비교 Job 매니페스트는 deploy 저장소 `ops/dr-compare-job.yaml` 이다. **Argo CD 가 동기화하지 않는 경로**라
  리허설 때 사람이 만들고 지운다.
- 이미지와 복원본 호스트는 파일에 쓰지 않고 토큰(`BACKEND_IMAGE`, `TARGET_HOST`)으로 둔다. 실행할 때
  돌고 있는 backend Deployment 에서 이미지를, `describe-db-instances` 에서 호스트를 읽어 채운다 —
  앱과 같은 버전으로 돌고, 파일에 ECR 주소가 남지 않는다.
- `envFrom` 은 **`backend-secrets`(앱 계정 `champs_app`) 하나뿐**이다. ECS 때는 migrate 태스크를 빌려
  DDL 계정(`MIGRATION_DATABASE_URL`)까지 들고 돌았다. 비교는 읽기만 하므로 주지 않는다.
- 이 ADR 결정 4 의 "PITR 리허설은 CronJob 이 아니라 수동 Job" 과 같은 방향이다.

### 이 ADR 이 정하지 않은 것

- External Secrets 로 옮길 시점.

## 근거

- **CNI** — "추천대로 (CNI의 정의를 정확히 몰라)". 정의를 모르는 상태에서 Claude 추천을 받아들였다는
  것까지 그대로 남긴다. 설명은 결정 직후(2026-12-07) 들었다.
- **시크릿** — "추천대로". 검토 결과 Claude 제안에 동의.
- **ECR 인증** — "추천대로 토큰 갱신을 일일히 하지 않으려고".
- **정기 작업** — "쿠버네티스 cronjob". 이유를 따로 덧붙이지 않았다. Claude 추천안과 같은 선택이다.
- **배포 전 스키마·시드 (결정 5)** — "A로 가자". 이유를 따로 덧붙이지 않았다. 검토 결과 Claude 추천안(PreSync 훅)에 동의.
- **DR 리허설 범위 (결정 6)** — "A로 하고 전환훈련까지 하자". 이유를 따로 덧붙이지 않았다. Claude 추천안(쪼개기)과 같은 선택이다.
  "전환훈련까지"는 리허설을 비교(⑤)에서 멈추지 않고 운영 백엔드를 복원본으로 돌렸다가 되돌리는
  단계(⑥⑦)까지 하라는 뜻이다.

## 포기한 것

- **NetworkPolicy 이상의 네트워크 기능** (Cilium 의 eBPF 관측 등).
- **시크릿의 단일 원본.** 스크립트를 돌린 순간부터 클러스터에 복사본이 생기고, Secrets Manager 에서
  값을 바꿔도 스크립트를 다시 돌리기 전까지 파드는 옛 값을 쓴다.
- **클러스터 밖의 시계.** 클러스터가 멈추면 06:00 수집도 멈춘다. 그걸 알려 줄 경보도 아직 없다.
- **스키마 변경 시점의 선택권 (결정 5).** 변경이 있는 sync 마다 마이그레이션이 먼저 돈다. "이미지만 먼저 올리고 스키마는 나중에"를 하려면 훅을 잠시 빼야 한다.
- **리허설 자동화 (결정 6).** 복원·삭제가 사람의 노트북에 남으므로 리허설은 사람이 기억해야 돈다.
  클러스터만으로는 처음부터 끝까지 돌릴 수 없다.

## 되돌리는 조건

- **시크릿 값을 바꾸고 스크립트 재실행을 잊는 일이 한 번이라도 생기면** External Secrets 로 옮긴다.
- **Calico 가 노드 메모리를 눈에 띄게 잡아먹거나 VXLAN 경로에서 막히면** 캡슐화 방식부터 바꿔 보고, 그래도 안 되면 CNI 를 다시 고른다 (클러스터 재구성 비용이 든다).
- **클러스터 장애로 06:00 수집이 빠지는 일이 생기면** 바깥 시계(EventBridge)를 다시 본다.
- **리허설을 정기 자동화하기로 하면** 결정 6 을 다시 본다. 그때 파드 단위 AWS 권한을 설계한다.
- **되돌릴 수 없는 마이그레이션(컬럼 삭제 등)이 생기면** 결정 5 를 다시 본다. 훅은 앱 롤아웃 전에 돌기 때문에, 롤아웃이 실패해 옛 버전이 남으면 옛 코드가 바뀐 스키마를 읽게 된다. 지금까지의 마이그레이션은 추가뿐이었다.

## 결과

2026-12-07 ~ 12-08, 운영 전환(ADR-025) 과정에서 확인한 것.

- **Calico** — v3.32.4, VXLAN. 설치에서 한 번 막혔다: 3.32 의 `tigera-operator.yaml` 에는 CRD 가 없고
  `operator-crds.yaml` 로 분리돼 있어서, Installation 리소스가 `no matches for kind` 로 거부됐다.
  CRD 를 먼저 적용하고 `kubectl wait --for condition=established` 로 기다린 뒤 해결
  (JOURNAL 2026-12-07). 노드 메모리 사용량은 **아직 측정하지 않았다.**
- **ECR 자격증명 공급자** — `ecr-credential-provider` v1.36.2 를 두 노드에 깔고 kubelet 플래그로 연결했다.
  두 노드 모두 ECR 이미지를 받아 파드를 띄웠다. 막힌 곳은 없었다.
- **시크릿 스크립트** — 값이 인자·파일·화면에 남지 않게 메모리에서 YAML 을 만들어 `kubectl apply -f -` 로
  넘겼다. 동작은 했고, PowerShell 5.1 이 BOM 없는 UTF-8 스크립트를 CP949 로 읽어 **한글 안내 문구만**
  깨졌다 (BOM 을 붙여 다시 저장하는 것으로 해결 예정).
- **결정 5 (PreSync 훅)** — 첫 실행(2026-12-08, 이미지 `5ebcfdae4a14`)이 15초 만에 끝났다. 마이그레이션은
  적용할 리비전이 없었고, 시드는 도구 178건을 포함해 적재됐다. 그 뒤 새 파드가 떴다. 순서를 사람이
  기억할 필요가 없었다.
- **CronJob — 첫 정기 실행 전에 결함이 나왔다.** 켜자마자 같은 정의로 수동 실행
  (`kubectl create job --from=cronjob/ingest`)해 보니 `CreateContainerConfigError` 로 컨테이너가 뜨지
  않았다. prod overlay 에서 더한 CronJob 에 네임스페이스가 없어서, Kustomize 가 base 의
  `backend-config`(pokehelper 네임스페이스)와 짝을 못 찾고 해시 없는 이름을 그대로 남겼다.
  overlay 에 `namespace: pokehelper` 를 넣어 고친 뒤 다시 실행해 63초 만에 성공했다(스냅샷 17 활성화,
  포켓몬 50종). kind 리허설에는 CronJob 이 없었고, 렌더링 확인은 이미지 태그 개수만 셌다 —
  **수동 실행을 하지 않았다면 첫 06:00 무인 실행이 이 오류로 멈췄을 것이다** (JOURNAL 2026-12-08).

- **첫 06:00 정기 실행 (2026-12-09)** — 사람 손 없이 성공했다. 스냅샷 18 활성화(포켓몬 50종),
  정리 0건. 같은 시간대에 ECS ingest 로그 그룹(`/ecs/pokehelper-prod/ingest`)에는 새 로그가 없었다 —
  EventBridge 스케줄이 꺼져 있어 수집이 한 번만 돌았다.

- **결정 6 — 클러스터 기준 DR 리허설 완주 (2026-12-09)** — 복원부터 전환 훈련, 되돌리기, 삭제까지 한 번에
  했다. 측정값과 명령은 `infra/terraform/README.md` 5-G 에 있다.
  - 4층 비교 Job 은 8초 만에 끝났다. 테이블 10개 / 19,672행, 네 층 모두 일치. **앱 계정 하나와 AWS 권한 0** 으로
    충분했다.
  - 복원 시간은 RDS 가 정하는 부분이라 11-26 ECS 리허설과 거의 같았다
    (`DB instance restarted` 까지 10분 53초, `available` 까지 35분 30초).
  - 전환(Secrets Manager 수정 → `create-secrets.ps1` → `rollout restart` 완료)은 73초, 되돌리기는 29초.
    11-26 ECS 는 4분 53초 / 3분 33초였지만 **끝점이 다르다** — 그때는 응답 확인까지, 이번에는 롤아웃 완료까지 쟀다.
  - 결정 2 에서 포기한 "시크릿의 단일 원본"을 처음 실제로 겪었다. Secrets Manager 를 고친 뒤 스크립트를
    다시 돌리는 단계가 전환에 하나 더 붙는다. 이번에는 절차에 있어서 잊지 않았다 — 되돌리는 조건(재실행을
    잊는 일)은 아직 일어나지 않았다.
  - `kubectl rollout restart` 를 두 번 했지만 Argo CD Application 은 `Synced Healthy` 로 남았다
    (JOURNAL 2026-12-09).

<!-- 아직 채울 것:
     - Calico · 노드 메모리 실측 -->

