import { NextResponse, type NextRequest } from "next/server";

/** Sign-in routes: reachable only while signed out. */
const SIGN_IN_PATHS = ["/login", "/signup"];

/**
 * `/invites/<token>/accept` is the credential: the token authorizes the claim and
 * the response is what issues the session cookie, so it has to be reachable while
 * signed out. Matched by prefix because the token is a dynamic segment.
 *
 * Unlike the sign-in routes above, an invite stays reachable when the visitor *is*
 * already signed in. Claiming one is how an existing account joins a second
 * organization, which is a normal thing for someone holding a session to do, so
 * redirecting them to `/` would make the invite unclaimable for exactly the people
 * who can already prove who they are. The accept handler is unauthenticated either
 * way and decides on its own between creating an account and attaching the existing
 * one, so whatever session happens to be in the browser neither helps nor hinders
 * the claim.
 */
const INVITE_PREFIXES = ["/invites/"];

function isInvite(pathname: string): boolean {
  return INVITE_PREFIXES.some((p) => pathname.startsWith(p));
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

  // Reachable signed out and signed in alike: the claim is authorized by the token
  // in the URL, never by the presence of a session. Checked before the sign-in
  // routes so a signed-in visitor is not bounced off an invite they can act on.
  if (isInvite(pathname)) {
    return NextResponse.next();
  }

  // These forms only do anything for a visitor who is not already signed in, so an
  // existing session is sent to the app rather than shown a login form.
  if (SIGN_IN_PATHS.includes(pathname)) {
    if (request.cookies.has(SESSION_COOKIE)) {
      return NextResponse.redirect(new URL("/", request.url));
    }
    return NextResponse.next();
  }

  // Everything else is protected, exactly as before.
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
    // `api` is excluded because next.config.js rewrites /api/* to the backend, so
    // those requests *are* the session's own traffic: POST /auth/login arrives
    // before any cookie exists and every other call arrives with one that this
    // function cannot judge (it only checks the browser's copy). Redirecting them
    // to /login would turn the API itself into the reason login cannot work, and
    // swallowing Set-Cookie would drop the session it was about to establish.
    "/((?!api|_next/static|_next/image|favicon.svg|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico)$).*)",
  ],
};
