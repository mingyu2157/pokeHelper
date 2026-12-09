# deploy-excerpt — 운영 매니페스트 저장소의 공개 사본

운영 클러스터는 별도 저장소 `pokeHelper-deploy` 의 `main` 을 Argo CD 가 동기화한다
([ADR-026](../docs/adr/026-gitops-repository-layout.md)). 그 저장소는 **비공개**다.
이 디렉터리는 그 저장소를 **그대로 옮긴 사본**이다.

| 항목 | 값 |
|---|---|
| 원본 | `pokeHelper-deploy` `main` |
| 원본 커밋 | `1d8a357d437bb843fd23835d43865fa7107ffcae` (2026-12-09) |
| 사본 위치 | [`repo/`](repo/) — 원본의 디렉터리 구조 그대로 |
| 원본과 다른 곳 | 아래 세 줄뿐이다. 그 밖에 원본의 `.gitignore` 는 옮기지 않았고(이 저장소에서 다르게 동작한다), 줄 끝은 이 저장소의 `.gitattributes` 규칙으로 정규화된다 |

## 가린 값

`repo/apps/pokehelper/overlays/prod/kustomization.yaml` 한 파일의 세 줄이다.

| 줄 | 사본의 값 | 원본에 있는 것 | 가린 이유 |
|---|---|---|---|
| `images[backend].newName` | `ACCOUNT_ID.dkr.ecr.ap-northeast-2.amazonaws.com/pokehelper/backend` | ECR 주소 (AWS 계정 ID 포함) | 계정 식별자 |
| `images[frontend].newName` | `ACCOUNT_ID.dkr.ecr.…/pokehelper/frontend` | 같음 | 같음 |
| `REDIS_URL` | `rediss://REDIS_PRIMARY_ENDPOINT:6379/0` | ElastiCache 엔드포인트 | 인프라 식별자 |

**비밀값(비밀번호·API 키·kubeconfig·deploy key)은 원본에도 없다.** 앱 시크릿은 클러스터에서
[`repo/scripts/create-secrets.ps1`](repo/scripts/create-secrets.ps1) 이 AWS Secrets Manager 에서 읽어
쿠버네티스 Secret 으로 만든다 — 값은 파일·화면·프로세스 인자에 남지 않는다
([ADR-028](../docs/adr/028-cluster-runtime-details.md) 결정 2).

## 어디부터 보면 되는가

| 파일 | 무엇 |
|---|---|
| [`repo/bootstrap/prod/applications/pokehelper.yaml`](repo/bootstrap/prod/applications/pokehelper.yaml) | Argo CD Application — 자동 동기화 · prune · selfHeal |
| [`repo/apps/pokehelper/base/`](repo/apps/pokehelper/base/) | 공통 매니페스트 (Kustomize base). 프로브 · 자원 요청 · securityContext · 토폴로지 분산 |
| [`repo/apps/pokehelper/base/gateway.yaml`](repo/apps/pokehelper/base/gateway.yaml), [`httproute.yaml`](repo/apps/pokehelper/base/httproute.yaml) | 클러스터 입구 — Gateway API, `/api/*`·`/health` 와 나머지 분기 ([ADR-027](../docs/adr/027-cluster-entrance-gateway-api.md)) |
| [`repo/apps/pokehelper/overlays/prod/migrate-job.yaml`](repo/apps/pokehelper/overlays/prod/migrate-job.yaml) | PreSync 훅 — 앱 롤아웃 전에 마이그레이션·시드 적재 (ADR-028 결정 5) |
| [`repo/apps/pokehelper/overlays/prod/ingest-cronjob.yaml`](repo/apps/pokehelper/overlays/prod/ingest-cronjob.yaml) | 매일 06:00 KST 수집 CronJob (ADR-028 결정 4) |
| [`repo/ops/dr-compare-job.yaml`](repo/ops/dr-compare-job.yaml) | DR 리허설 4층 비교 Job — Argo CD 가 동기화하지 않는 경로 (ADR-028 결정 6, [5-G](../infra/terraform/README.md)) |
| [`repo/platform/`](repo/platform/) | 남이 만든 소프트웨어의 Helm values (Argo CD, Envoy Gateway) |

원본 저장소 자체의 안내는 [`repo/README.md`](repo/README.md) 에 있다. 그 안의 "비공개 무료 저장소라
브랜치 보호를 쓸 수 없다"는 원본 저장소에 대한 설명이고, 여전히 사실이다.

## 한계 — 사본이라서

- **원본과 어긋날 수 있다.** 이 디렉터리는 위 커밋 시점의 사본이다. 원본이 바뀌면 아래 절차로 다시 만든다.
  릴리스마다 바뀌는 이미지 태그(`newTag`)는 사본이 원본보다 뒤처져 있을 수 있다.
- **이 사본으로는 클러스터를 만들 수 없다.** 가린 세 값이 없으면 이미지를 받지 못하고 Redis 에 붙지 못한다.
- **Argo CD 는 이 디렉터리를 보지 않는다.** 운영에 영향이 없다.

## 다시 만드는 법

두 저장소를 나란히 클론한 상태에서, 이 저장소의 루트에서 실행한다 (Git Bash).

```bash
rm -rf deploy-excerpt/repo && mkdir -p deploy-excerpt/repo
git -C ../pokeHelper-deploy fetch origin
git -C ../pokeHelper-deploy archive origin/main | tar -x -C deploy-excerpt/repo
rm deploy-excerpt/repo/.gitignore
sed -i -E \
  -e 's#newName: [0-9]{12}\.dkr\.ecr\.ap-northeast-2\.amazonaws\.com/#newName: ACCOUNT_ID.dkr.ecr.ap-northeast-2.amazonaws.com/#' \
  -e 's#REDIS_URL=rediss://[^:]+:6379/0#REDIS_URL=rediss://REDIS_PRIMARY_ENDPOINT:6379/0#' \
  deploy-excerpt/repo/apps/pokehelper/overlays/prod/kustomization.yaml

# ★ 가렸는지 확인 — 아무것도 나오지 않아야 한다
grep -rnE '[0-9]{12}|cache\.amazonaws\.com' deploy-excerpt/

git -C ../pokeHelper-deploy rev-parse origin/main   # 위 표의 '원본 커밋' 을 이 값으로 고친다
```

★ 원본에 **새로운 식별자**(다른 AWS 엔드포인트, 계정 ID 가 든 ARN 등)가 생기면 `sed` 가 가리지 못한다.
그래서 마지막 `grep` 을 건너뛰지 않는다. 원본에 새 파일이 생겼으면 그 파일도 직접 읽어 본다.
