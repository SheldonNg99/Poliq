import { NextResponse, type NextRequest } from "next/server";

/** Routes reachable without a session. */
const PUBLIC_PATHS = ["/login", "/signup"];

/**
 * `/invites/<token>/accept` is the credential: the token authorizes the claim and
 * the response is what issues the session cookie, so it has to be reachable while
 * signed out. Matched by prefix because the token is a dynamic segment.
 */
const PUBLIC_PREFIXES = ["/invites/"];

function isPublic(pathname: string): boolean {
  return PUBLIC_PATHS.includes(pathname) || PUBLIC_PREFIXES.some((p) => pathname.startsWith(p));
}

/**
 * Name of the session cookie set by the backend on register/login. Kept in sync
 * with AUTH_COOKIE_NAME in backend/src/rag/core/config.py; middleware runs on the
 * edge runtime and cannot read the backend's settings.
 */
const SESSION_COOKIE = "access_token";

/**
 * Optimistic redirect: the cookie is HttpOnly, so this only checks that one was
 * issued. A stale or forged cookie still passes here and is rejected by
 * /auth/me, which the client uses as the real check.
 */
export function middleware(request: NextRequest) {
  const { pathname, search } = request.nextUrl;

  if (isPublic(pathname)) {
    // Already signed in, no reason to show the login form.
    if (request.cookies.has(SESSION_COOKIE)) {
      return NextResponse.redirect(new URL("/", request.url));
    }
    return NextResponse.next();
  }

  if (!request.cookies.has(SESSION_COOKIE)) {
    const url = new URL("/login", request.url);
    if (pathname !== "/") url.searchParams.set("next", `${pathname}${search}`);
    return NextResponse.redirect(url);
  }

  return NextResponse.next();
}

export const config = {
  matcher: [
    // Everything except Next internals, the favicon and static image assets.
    "/((?!_next/static|_next/image|favicon.svg|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
