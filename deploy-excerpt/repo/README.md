# pokeHelper-deploy

pokeHelper 의 쿠버네티스 매니페스트 저장소.
Argo CD 가 이 저장소의 `main` 을 보고 클러스터를 그 상태로 맞춘다.

앱 코드 · Dockerfile · Terraform · 설계 기록은 pokeHelper 저장소에 있다
(ADR-025 쿠버네티스 이전, ADR-026 이 저장소의 구조).

## 규칙

- `main` 에 있는 것이 곧 클러스터 상태다. 변경은 브랜치 → PR → 머지로만 한다.
  (비공개 무료 저장소라 브랜치 보호를 쓸 수 없다. 기술이 아니라 규칙으로 지킨다.)
- 환경은 브랜치가 아니라 디렉터리로 나눈다.
- 클러스터를 kubectl 로 직접 고치지 않는다. 고칠 것은 여기서 고친다.
- 비밀값(비밀번호 · API 키 · kubeconfig · `admin.conf` · deploy key 개인키 · join 토큰)은 커밋하지 않는다.

## 구조

채워지는 대로 갱신한다.

```
bootstrap/<환경>/                  Argo CD가 생기기 전에 손으로 적용하는 것
apps/pokehelper/base/             모든 환경 공통 매니페스트 (Kustomize)
apps/pokehelper/overlays/local/   kind — 로컬 검증
apps/pokehelper/overlays/prod/    운영 클러스터
platform/                         남이 만든 소프트웨어의 Helm values (Argo CD 등)
clusters/<환경>/                  Argo CD 에게 "무엇을 어디에" 알려주는 Application 정의
```

## 운영 반영

1. pokeHelper 에서 `develop → main` 머지, 이미지를 ECR 에 push
2. 이 저장소에서 `apps/pokehelper/overlays/prod` 의 이미지 태그를 바꾸는 PR
3. 머지하면 Argo CD 가 동기화한다

롤백은 2번 커밋을 `git revert` 한다.