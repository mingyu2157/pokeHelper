<#
운영 클러스터에 앱 시크릿을 만든다 (ADR-028 결정 2 — 스크립트 방식).

원본은 AWS Secrets Manager 의 `pokehelper-prod/app` 하나다 (ADR-022).
이 스크립트는 그 값을 읽어 쿠버네티스 Secret 으로 **복사**만 한다.

★ 값은 어디에도 쓰지 않는다.
  - 화면에 출력하지 않는다 (키 이름만 출력).
  - 파일로 저장하지 않는다.
  - `kubectl --from-literal` 을 쓰지 않는다 — 값이 프로세스 인자로 남는다.
    대신 메모리에서 YAML 을 만들어 표준입력으로 넘긴다.

★ 값이 바뀌면(비밀번호 교체, PITR 복구로 엔드포인트 변경) 이 스크립트를 다시
  돌리고 Deployment 를 재시작해야 한다. Secret 이 바뀌어도 Pod 는 저절로
  재시작되지 않는다.

사용법:
  $env:KUBECONFIG = "$HOME\.kube\pokehelper-prod.yaml"
  .\scripts\create-secrets.ps1
#>
param(
    [string]$AwsProfile = "pokehelper",
    [string]$SecretId = "pokehelper-prod/app",
    [string]$Namespace = "pokehelper",
    [string]$ExpectedContext = "pokehelper-prod"
)

$ErrorActionPreference = "Stop"

# 무엇을 어디에 만드는가. ECS 태스크 정의의 시크릿 목록과 같다 (infra/terraform/ecs.tf).
#   backend  : 앱·수집 CronJob — DML 계정만
#   migrate  : alembic·시드 적재 Job — DDL 계정 포함
$Secrets = [ordered]@{
    "backend-secrets" = @("DATABASE_URL", "METRICS_TOKEN")
    "migrate-secrets" = @("DATABASE_URL", "MIGRATION_DATABASE_URL", "METRICS_TOKEN")
}

# ── 1. 엉뚱한 클러스터에 쓰지 않는다 ─────────────────────
$context = kubectl config current-context
if ($context -ne $ExpectedContext) {
    throw "현재 컨텍스트가 '$context' 다. '$ExpectedContext' 에서만 실행한다. `$env:KUBECONFIG 를 확인한다."
}

# ── 2. 원본 읽기 (값은 변수에만 둔다) ─────────────────────
$raw = aws secretsmanager get-secret-value --secret-id $SecretId --query SecretString --output text --profile $AwsProfile
if ($LASTEXITCODE -ne 0) { throw "Secrets Manager 에서 읽지 못했다. aws sso login --profile $AwsProfile 을 먼저 한다." }
$source = $raw | ConvertFrom-Json
Remove-Variable raw

# ── 3. 네임스페이스 (Argo CD 가 나중에 같은 이름을 넘겨받는다) ──
kubectl create namespace $Namespace --dry-run=client -o yaml | kubectl apply -f - | Out-Null

# ── 4. Secret 생성·갱신 ──────────────────────────────────
foreach ($name in $Secrets.Keys) {
    $lines = foreach ($key in $Secrets[$name]) {
        $value = $source.$key
        # 빈 값으로 만들면 앱이 기본값으로 조용히 뜬다 — 여기서 멈춘다.
        if ([string]::IsNullOrWhiteSpace($value)) { throw "$SecretId 의 $key 가 비어 있다" }
        $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($value))
        "  ${key}: $encoded"
    }
    $manifest = @(
        "apiVersion: v1"
        "kind: Secret"
        "metadata:"
        "  name: $name"
        "  namespace: $Namespace"
        "type: Opaque"
        "data:"
    ) + $lines
    ($manifest -join "`n") | kubectl apply -f - | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$name 적용 실패" }
    Write-Host "$name <- $($Secrets[$name] -join ', ')"
}

Remove-Variable source
Write-Host "완료. 값이 바뀐 경우 Deployment 를 재시작한다: kubectl rollout restart deployment -n $Namespace"