/**
 * 백엔드 주소. 호출하는 쪽이 브라우저냐 서버냐에 따라 다르다.
 *
 * ★ 둘을 하나로 합치면 한쪽이 깨진다 ★
 *
 * - 브라우저는 컨테이너 네트워크를 모른다. `http://backend:8000` 은 못 찾는다.
 * - 서버 컴포넌트는 컨테이너 **안**에서 돈다. `http://localhost:8000` 은
 *   프론트 자기 자신을 가리킨다.
 *
 * 그래서 변수를 둘로 나누고, 서버용은 컨테이너 네트워크 이름을 기본값으로 둔다.
 */

const DEFAULT_API_URL = "http://localhost:8000";

/**
 * ★ `??` 만 쓰면 빈 문자열이 통과한다 ★
 *
 * `??` 는 null/undefined 에서만 기본값으로 넘어간다. compose 가 변수를
 * **빈 값으로** 넘기면(오타, 미설정 변수 치환) `""` 가 그대로 쓰여서
 * `fetch("/api/...")` 가 되고, 서버 컴포넌트에서는 상대 경로를 해석할 기준이
 * 없어 `ECONNREFUSED` 로 끝난다. 원인이 URL 이라는 게 드러나지 않는다.
 */
function fromEnv(...candidates: (string | undefined)[]): string {
  for (const candidate of candidates) {
    if (candidate && candidate.trim() !== "") {
      return candidate;
    }
  }
  return DEFAULT_API_URL;
}

/**
 * 브라우저에서 쓰는 주소. **지정이 없으면 빈 문자열 = 페이지와 같은 오리진의
 * 상대 경로**(`/health`)다 (ADR-024).
 *
 * ★ 이 값은 실행 시점에 바꿀 수 없다 ★
 *
 * Next.js 는 `NEXT_PUBLIC_*` 를 `next build` 때 번들에 **문자열로 박아 넣는다.**
 * 컨테이너·ECS 태스크 정의의 환경변수는 Node 서버 프로세스만 보고, 브라우저가
 * 받는 정적 JS 는 이미 만들어진 파일이다. 전에는 여기도 `fromEnv` 를 써서, 빌드
 * 때 값이 없으면 `http://localhost:8000` 이 박혔다 — 운영 방문자의 브라우저가
 * **자기 PC** 를 불렀다 (JOURNAL 2026-11-24).
 *
 * - 운영: 비워서 빌드한다. ALB 가 같은 도메인의 `/api/*`·`/health` 를 백엔드로
 *   보내므로 상대 경로가 그대로 닿는다. 이미지가 도메인에 묶이지 않는다.
 * - 로컬 개발(`next dev`): 프론트 3000 / 백엔드 8000 으로 오리진이 달라 compose 가
 *   값을 준다. dev 서버는 요청 때 번들을 만들므로 그 값이 반영된다.
 *
 * `fromEnv` 의 빈 문자열 경고는 **서버 쪽** 이야기다(상대 경로의 기준이 없다).
 * 브라우저에서는 빈 문자열이 "현재 오리진"이라는 뜻으로 정확히 동작한다.
 */
export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL?.trim() ?? "";

/** 서버 컴포넌트·라우트 핸들러에서 쓰는 주소. 번들에 들어가지 않는다. */
export const SERVER_API_BASE_URL = fromEnv(
  process.env.SERVER_API_URL,
  process.env.NEXT_PUBLIC_API_URL,
);
