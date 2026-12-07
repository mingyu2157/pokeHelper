# pokeHelper — 포켓몬 챔피언스 파티 구축 · 선출 판단 보조

포켓몬 챔피언스(Pokémon Champions) 실전배틀 유저를 위한 **파티 구축 + 선출 판단 보조 서비스**다.
모든 수치는 결정론적 계산 엔진이 만들고, LLM 은 그 수치를 **해석·설명**하는 역할만 한다.
모든 출력에는 근거(수치·출처)가 붙는다.

- 서비스: https://paoriprofessor.click (AWS ECS Fargate 운영 중)
- 상태: 계산 엔진 · 데이터 수집 · 메타 현황 화면 · AWS 배포까지 구현. 선출 추천 · LLM 설명 · 파티 빌더는 미구현 ([로드맵](#-로드맵))

```
        ┌─ 결정론적 계산 영역 ─────────────┐   ┌─ LLM 영역 ──────────┐
입력 ──▶│  순수 함수 계산 엔진              │──▶│  수치 해석 · 설명    │──▶ 응답
        │  외부 의존성 0 · 테스트로 검증     │   │  숫자 생성 금지      │
        └──────────────────────────────────┘   └─────────────────────┘
             모든 수치가 여기서만 나온다           여기서 나온 숫자는 버린다
```

LLM 에게 "이 공격이 몇 % 들어가?"를 물으면 그럴듯하지만 검증할 수 없는 숫자가 나온다.
그래서 수치를 전부 테스트 가능한 쪽으로 밀어내고, 두 영역의 경계를 구조로 지킨다.

---

## ✨ 주요 기능

| 기능 | 상태 | 설명 |
|---|---|---|
| 계산 엔진 | ✅ 구현 | 실수치 · 타입 상성 · 데미지(난수 16단계 전부) · 확정/난수 n타 · 스피드 라인 · 행동 순서 |
| 노력치 미세조정 솔버 | ✅ API 만 | "이 공격을 버틴다 / 이 상대를 추월한다" 같은 제약을 만족하는 최소 배분 탐색. 해가 없으면 충돌하는 제약을 알려준다 |
| 메타 현황 | ✅ 화면 | 사용 순위와 포켓몬별 기술·도구·성격·특성 채용률. 모든 통계 화면에 출처 표기 |
| 일일 데이터 수집 | ✅ 운영 | 매일 06:00 KST 공개 API 수집 → 검증 통과 시에만 새 스냅샷 활성화 |
| 선출 추천 · LLM 설명 · 파티 빌더 | ⬜ 미구현 | Phase 3~5 |

**챔피언스는 본가와 규칙이 다르다.** Lv.50 · 개체값 31 고정, 노력치는 스탯당 0~32 · 총합 66
포인트 방식이고, 기술 위력·명중·PP 도 패치로 조정됐다. 본가 공식이나 데이터를 그대로 쓰면
조용히 틀리기 때문에 공식과 시드 데이터를 전부 챔피언스 기준으로 따로 관리한다
([CLAUDE.md 5장](CLAUDE.md), [ADR-009](docs/adr/009-move-data-source.md)).

---

## 🛠 기술 스택

| 영역 | 기술 |
|---|---|
| 백엔드 | Python 3.12 · FastAPI · Pydantic v2 · uv |
| DB · 캐시 | PostgreSQL 16 · SQLAlchemy 2 (async) · Alembic · Redis 7 |
| 프론트엔드 | Next.js 16 (App Router) · TypeScript · Tailwind CSS · shadcn/ui |
| 데이터 수집 | 로컬: Airflow (DockerOperator) / 운영: EventBridge Scheduler → ECS 태스크 |
| 인프라 | AWS — ECS Fargate · ALB · RDS · ElastiCache · ECR · Route 53 · ACM · Secrets Manager |
| IaC · CI | Terraform · GitHub Actions · Docker (linux/arm64) |
| 관측 | 로컬: Prometheus · Grafana / 운영: CloudWatch Logs · AWS Budgets |
| 품질 | pytest · ruff · mypy --strict (domain 한정) |
| LLM | Anthropic Claude API (백엔드에서만 호출, Phase 4 예정) |

선정 근거: [ADR-001](docs/adr/001-tech-stack.md) · [ADR-004](docs/adr/004-postgres-jsonb.md) · [ADR-006](docs/adr/006-data-pipeline-stack.md) · [ADR-020](docs/adr/020-production-topology.md)

---

## 🚀 빠른 시작

**사전 준비**: Docker Desktop. 실행·테스트는 **항상 컨테이너 안에서** 한다 (호스트 `.venv` 는 에디터 전용).

```bash
git clone https://github.com/mingyu2157/pokeHelper.git
cd pokeHelper
cp .env.example .env
docker compose up -d

# 스키마 + 시드
docker compose exec backend uv run alembic upgrade head
docker compose exec backend uv run python -m scripts.load_seed_to_db

# 사용률 수집 (요청 간 1초, 약 50초)
docker compose exec backend uv run python -m scripts.run_ingest --limit 50
```

| 주소 | 내용 |
|---|---|
| http://localhost:3000 | 프론트엔드 (`/meta` 메타 현황) |
| http://localhost:8000/health | 백엔드 헬스체크 |
| http://localhost:8000/docs | API 문서 (OpenAPI) |

선택 구성 — 필요할 때만 띄운다:

```bash
docker compose --profile airflow up -d          # Airflow  http://localhost:8080
```

관측 스택(Prometheus · Grafana)은 [infra/observability/README.md](infra/observability/README.md),
운영 이미지를 로컬에서 검증하는 방법은 [docker-compose.prod.yml](docker-compose.prod.yml) 맨 위 주석에 있다.

---

## 📁 저장소 구조

```
pokehelper/
├── backend/
│   ├── app/
│   │   ├── domain/          # ★ 순수 계산 엔진 — DB·HTTP·LLM import 금지
│   │   ├── services/        # 유스케이스 조합
│   │   ├── ingestion/       # 외부 공개 API 수집 어댑터
│   │   ├── repositories/    # DB 접근
│   │   ├── db/              # 세션 · ORM 모델
│   │   └── api/v1/          # 라우터 (얇게 유지)
│   ├── data/                # 마스터 시드 (포켓몬 · 기술 · 성격 · 한영 명칭 매핑)
│   ├── scripts/             # 수집 · 시드 적재 · 백업/복구 검증 CLI
│   ├── alembic/             # 마이그레이션
│   └── tests/               # unit / integration / rehearsal
├── frontend/src/            # Next.js (app · components · lib/api · types)
├── infra/
│   ├── terraform/           # AWS 전체 구성 + 배포·복구 절차 README
│   ├── scripts/             # 이미지 빌드·푸시 (push-images.ps1)
│   ├── airflow/             # 로컬 스케줄러
│   └── observability/       # Prometheus · Grafana · 경보 규칙
├── docs/                    # ADR · JOURNAL · 테스트 전략 · 런북
├── docker-compose.yml       # 로컬 개발
└── docker-compose.prod.yml  # 운영 이미지 로컬 검증
```

---

## 🏗 아키텍처

### 코드 계층

```
api ──▶ services ──▶ domain          (domain 은 아무것도 import 하지 않는다)
              └────▶ repositories ──▶ db
```

외부 데이터가 깨져도 계산 기능은 100% 동작해야 한다. 그래서 외부에서 가져오는 것은
**"사람들이 무엇을 고르는가"(사용률·채용률)** 뿐이고, 종족값·기술 수치는 커밋된 시드,
데미지·실수치·스피드는 전부 엔진이 계산한다.

### 운영 구성 (AWS, ap-northeast-2)

```
사용자 ──HTTPS──▶ Route 53 ──▶ ALB (ACM 인증서)
                                 ├─ /api/* · /health ──▶ ECS 서비스 backend  (FastAPI)
                                 └─ 그 외              ──▶ ECS 서비스 frontend (Next.js)
                                                              │
     EventBridge Scheduler (매일 06:00 KST) ──▶ ECS 태스크 ingest ──▶ 외부 공개 API
                                                              │
                         프라이빗 서브넷: RDS PostgreSQL 16 · ElastiCache Redis 7
```

| 항목 | 구성 |
|---|---|
| 네트워크 | VPC · 퍼블릭 서브넷 2(태스크) · 프라이빗 서브넷 2(RDS · Redis) · **NAT 없음** |
| 접근 통제 | 태스크 보안그룹은 ALB 보안그룹에서 오는 트래픽만 허용. 규칙은 테스트로 강제 |
| 컴퓨트 | Fargate ARM64 — backend 0.5 vCPU / 2 GB, frontend 0.25 vCPU / 512 MB, 각 1개 |
| 데이터 | RDS `db.t4g.micro` (Single-AZ, 자동 백업 · PITR) · ElastiCache `cache.t4g.micro` |
| 시크릿 | Secrets Manager — Terraform 은 빈 시크릿만 만들고 값은 따로 넣는다 |
| 배포 안전장치 | ECS circuit breaker 자동 롤백 · 이미지 태그 = git SHA (ECR IMMUTABLE) |
| 비용 | 예상 월 약 $98 ([ADR-020](docs/adr/020-production-topology.md)) · AWS Budgets 월 $150 경보 |

브라우저는 백엔드를 **같은 오리진 상대 경로**로 부르고 ALB 가 경로로 나눈다.
그래서 한 번 빌드한 이미지를 환경과 무관하게 그대로 배포한다 ([ADR-024](docs/adr/024-browser-api-same-origin.md)).

---

## 📡 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/health` | 헬스체크 (DB 를 보지 않는 liveness) |
| GET | `/api/v1/meta/usage` | 사용 순위 — 출처 · 수집 시각 포함 |
| GET | `/api/v1/meta/pokemon/{pokemon_id}` | 포켓몬별 채용률 상세 |
| POST | `/api/v1/calc/ev-tune` | 노력치 미세조정 솔버 |

```bash
curl -s https://paoriprofessor.click/api/v1/meta/usage
```

통계 응답에는 출처 표기가 **기본값 없는 필수 필드**로 들어간다. 원본 데이터를 그대로
내보내는 덤프 엔드포인트는 두지 않는다 (데이터 제공처 라이선스 조건, [ADR-018](docs/adr/018-meta-read-api-and-attribution.md)).
전체 스키마는 [backend/openapi.json](backend/openapi.json).

---

## 🔧 환경 변수

전체 목록과 설명은 [.env.example](.env.example) 에 있다. 주요 항목:

| 변수 | 설명 |
|---|---|
| `DATABASE_URL` · `MIGRATION_DATABASE_URL` · `READONLY_DATABASE_URL` | 앱 · 마이그레이션 · 읽기 전용 계정을 분리한다 ([ADR-015](docs/adr/015-least-privilege-db-accounts.md)) |
| `REDIS_URL` · `RATE_LIMIT_BACKEND` | 캐시 · 요청 제한 저장소 |
| `APP_ENV` | `production` 이면 운영 필수 설정이 빠졌을 때 **기동을 거부**한다 |
| `CORS_ORIGINS` · `TRUST_PROXY_HEADERS` · `METRICS_TOKEN` | 운영 보호장치 |
| `NEXT_PUBLIC_API_URL` | 로컬 개발 전용. 운영 빌드는 비워서 같은 오리진을 쓴다 |

운영에서는 `.env` 가 아니라 Secrets Manager 와 ECS 태스크 정의로 주입한다.
`.env` · `terraform.tfvars` 는 커밋하지 않는다.

---

## 🧪 테스트

2026-12-04 측정 (develop `4eb8b63`, 백엔드 컨테이너 안).

```
기본 실행          1,025 passed   (복구 리허설 33 제외)
테스트 함수          892개         (파라미터 전개 후 1,058 — 단위 598 / 통합 426 / 리허설 33 / 시스템 1)
도메인 커버리지        99%          (app/domain, 1,039문 중 2문 미실행)
인프라(Terraform)    201개         (.tf 소스를 파싱해 보안그룹 · IAM · ECS 등 규칙을 단정)
```

```bash
docker compose exec backend uv run pytest            # 기본 (리허설 제외)
docker compose exec backend uv run pytest -m rehearsal   # 백업→복구 리허설 (전용 컨테이너 필요)
docker compose exec backend uv run ruff check .
docker compose exec backend uv run mypy app/domain/
```

- DB 통합 테스트는 SQLite 가 아니라 **실제 PostgreSQL 16 컨테이너**로 돈다.
- 인프라 테스트는 파싱이 빗나가면 조용히 통과할 수 있어서, 돌연변이를 넣어 탐지되는지 따로 확인했다 (65건 중 64건 탐지, 뚫린 1건은 검사 추가).
- 운영 DB 는 시점 복구(PITR) 리허설로 복원 34분 · 서비스 전환 4분 53초를 실측했다 ([infra/terraform/README.md](infra/terraform/README.md) 5-G).

**아직 없는 것**: 골든 데미지 케이스(게임 실측 필요 — [ADR-003](docs/adr/003-damage-chain.md) 은 `잠정 채택`), E2E,
커버리지 CI 게이트, 운영 경보 수신처. 전체 목록은 [TEST_STRATEGY §6](docs/TEST_STRATEGY.md#6-현재-한계).

---

## 🔄 CI/CD

| 워크플로 | 시점 | 내용 |
|---|---|---|
| [ci.yml](.github/workflows/ci.yml) `backend` | PR · push | ruff → format → mypy → OpenAPI 스키마 최신 여부 → DB 계정 생성 → 마이그레이션 → 시드 → pytest |
| [ci.yml](.github/workflows/ci.yml) `frontend` | PR · push | eslint → API 타입 재생성 확인 → 타입체크 → 빌드 → **번들에 localhost 주소가 있으면 실패** |
| [ci.yml](.github/workflows/ci.yml) `prod-image` | PR · push | 운영 이미지 빌드 → 필수 파일 · 비루트 · 개발 의존성 없음 확인 → 기동 + 로그 검사 |
| [arm-image.yml](.github/workflows/arm-image.yml) | Dockerfile · 의존성 변경 PR | linux/arm64 이미지 빌드 · 기동 확인 |

**배포(CD)는 수동이다.** CI 에는 AWS 자격증명을 두지 않았고, 아래 절차로 사람이 배포한다.

---

## ☁️ 배포 (Terraform)

```powershell
aws sso login --profile pokehelper
.\infra\scripts\push-images.ps1               # ARM64 이미지를 git SHA 태그로 ECR 에 푸시
# terraform.tfvars 의 image_tag 를 같은 SHA 로 바꾼 뒤
cd infra\terraform
terraform plan "-out=deploy.tfplan"
terraform apply deploy.tfplan
```

처음 구축(상태 버킷 · 단계별 apply · 시크릿 입력 · DB 계정 · 스키마), DB 시점 복구,
내리는 절차는 [infra/terraform/README.md](infra/terraform/README.md) 에 실행해 확인한 명령으로 정리돼 있다.

---

## 📚 문서

| 문서 | 내용 |
|---|---|
| [docs/adr/](docs/adr/) | 설계 결정 기록 28건 — 선택지 · 근거 · 포기한 것 · **되돌리는 조건** · 결과 |
| [docs/decisions/JOURNAL.md](docs/decisions/JOURNAL.md) | 결정 · 문제 해결 일지 78건 — 증상 · 기대 동작 · 재현 절차 · 원인 · 해결 |
| [docs/TEST_STRATEGY.md](docs/TEST_STRATEGY.md) | 테스트 레벨 · 설계 기법 매핑 · 테스트 오라클 문제 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 장애 1차 대응 (실행해 확인한 명령만, 나머지는 `미검증` 표시) |
| [infra/terraform/README.md](infra/terraform/README.md) | AWS 구축 · 배포 · 복구 리허설 절차 |
| [CLAUDE.md](CLAUDE.md) | 작업 규칙과 계산 명세 (진실의 원천) |

주요 결정 몇 가지:

| 주제 | 결정 | 기록 |
|---|---|---|
| 명칭 매핑 | 퍼지 매칭 금지 · 정확 일치만 · 실패 시 fail-closed | [ADR-005](docs/adr/005-name-mapping-defense.md) |
| 노력치 솔버 | 이진 탐색 대신 선형 스캔 — 경계에서 "1포인트 적은 오답"이 조용히 나오는 것을 막는다 | [ADR-008](docs/adr/008-solver-search-strategy.md) · [ADR-017](docs/adr/017-constraint-combination-search.md) |
| 출처 표기 | UI 문구가 아니라 응답 스키마의 필수 필드로 강제 | [ADR-013](docs/adr/013-attribution-contract.md) · [ADR-018](docs/adr/018-meta-read-api-and-attribution.md) |
| 백업 | "덤프 생성"이 아니라 "복구 성공"을 기준으로 4단계 비교 검증 | [ADR-014](docs/adr/014-restore-rehearsal.md) · [ADR-023](docs/adr/023-sequence-comparison-direction.md) |
| 운영 구성 | NAT Gateway 없이 퍼블릭 서브넷 태스크 + 보안그룹 | [ADR-020](docs/adr/020-production-topology.md) |
| 시크릿 | Secrets Manager 시크릿 1개(JSON 키) · 값은 Terraform 밖에서 넣는다 | [ADR-022](docs/adr/022-secret-storage.md) |

---

## 🗺 로드맵

| | Phase | 내용 | 상태 |
|---|---|---|---|
| ✅ | 0 | 저장소 · Docker Compose · CI 뼈대 | 완료 |
| ✅ | 1 | 도메인 계산 엔진 + 테스트 | 완료 (골든 데미지 케이스는 게임 실측 트랙으로 남음) |
| 🔄 | 2 | 데이터 수집 + DB | 수집 · 스냅샷 · 메타 화면 완료. **도구 한글명 매핑이 남음** (화면에 `한글명 미등록` 으로 표시) |
| ⬜ | 3 | 선출 추천 API + 화면 | |
| ⬜ | 4 | LLM 설명 레이어 | |
| ⬜ | 5 | 파티 빌더 | |
| ✅ | 6 | AWS 배포 (ECS Fargate · Terraform) | 운영 중. 진행 중: EC2 2대 kubeadm 클러스터 + Argo CD 로 이전 ([ADR-025](docs/adr/025-self-managed-kubernetes.md)). 남은 것: 운영 경보 수신 |

---

## 📄 데이터 출처 · 라이선스

- **배틀 데이터**: Battle data provided by [Pokémon Champions Battle Data](https://championsbattledata.com)
  — 공개 API 사용. 영구 미러 · 경쟁 API · 대량 다운로드를 제공하지 않는다.
- **기술 수치 · 도구 목록**: op.gg 포켓몬 챔피언스 — 출처 표기 조건 하에 비영리 개인 프로젝트로 사용 ([ADR-009](docs/adr/009-move-data-source.md)). 도구는 범위와 한글명 대조에만 쓴다.
- **한국어 명칭**: PokéAPI (포켓몬·특성·성격·도구의 한글명 본값, 종족값 등 교차검증).

포켓몬 공식 제휴가 아니며 포켓몬 관련 상표권을 주장하지 않는다.
데이터 이용 조건은 [CLAUDE.md 8-2](CLAUDE.md) 에 협상 불가 항목으로 정리돼 있다.
저장소 코드에 별도의 오픈소스 라이선스는 지정하지 않았다.
