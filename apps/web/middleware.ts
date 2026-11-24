import { NextRequest, NextResponse } from "next/server";

const SESSION_COOKIE_NAME = process.env.SESSION_COOKIE_NAME || "lodge_session";
const PUBLIC_PATHS = new Set([
  "/",
  "/login",
  "/activate",
  "/forgot-password",
  "/reset-password",
  "/icon.svg",
  "/sw.js",
  "/offline.html",
  "/offline.js",
  "/manifest.webmanifest",
]);

function mediaOrigins(): string[] {
  const values = (
    process.env.MEDIA_PUBLIC_ORIGIN ||
    (process.env.APP_ENV === "production" ? "" : "http://localhost:9000")
  ).split(",");
  return values.flatMap((value) => {
    try {
      const url = new URL(value.trim());
      if (
        url.username ||
        url.password ||
        url.search ||
        url.hash ||
        ![
          "https:",
          ...(process.env.APP_ENV === "production" ? [] : ["http:"]),
        ].includes(url.protocol)
      )
        return [];
      return [url.origin];
    } catch {
      return [];
    }
  });
}

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const asset =
    pathname.startsWith("/_next/") ||
    pathname.startsWith("/icons/") ||
    pathname.startsWith("/branding/") ||
    [
      "/sw.js",
      "/offline.html",
      "/offline.js",
      "/icon.svg",
      "/favicon.ico",
      "/manifest.webmanifest",
    ].includes(pathname);
  const nonce = btoa(
    String.fromCharCode(...crypto.getRandomValues(new Uint8Array(16))),
  );
  const media = [...new Set(mediaOrigins())].join(" ");
  const development = process.env.NODE_ENV === "development";
  const csp = [
    "default-src 'self'",
    "base-uri 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
    `img-src 'self' data: blob: ${media}`,
    "font-src 'self' data:",
    "style-src 'self' 'unsafe-inline'",
    asset
      ? "script-src 'self'"
      : `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${development ? " 'unsafe-eval'" : ""}`,
    `connect-src 'self' ${media}${development ? " ws: wss:" : ""}`,
    "form-action 'self'",
    "worker-src 'self'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  let response: NextResponse;
  if (
    asset ||
    PUBLIC_PATHS.has(pathname) ||
    pathname === "/guest" ||
    pathname.startsWith("/guest/") ||
    request.cookies.get(SESSION_COOKIE_NAME)?.value
  ) {
    response = NextResponse.next({ request: { headers } });
  } else {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.searchParams.set("next", pathname);
    response = NextResponse.redirect(url);
  }
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set(
    "Cache-Control",
    asset ? "no-cache" : "private, no-store",
  );
  return response;
}

export const config = { matcher: ["/((?!api|_next/static|_next/image).*)"] };
