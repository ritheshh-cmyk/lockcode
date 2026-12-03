import { NextRequest } from "next/server";
import { cookies } from "next/headers";

export const ADMIN_COOKIE_NAME = "titan_admin_session";
const SESSION_TTL_SECONDS = 60 * 60 * 24; // 24 hours

function getSigningSecret(): string {
  return (
    process.env.ADMIN_TOKEN ||
    process.env.APP_SECRET ||
    process.env.SUPABASE_SERVICE_ROLE_KEY ||
    "lockapp-admin-token-2026"
  );
}

async function hmacSignHex(payload: string): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(getSigningSecret()),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(payload));
  return Array.from(new Uint8Array(sig))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function timingSafeStringEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export async function createSignedAdminSessionToken(): Promise<string> {
  const exp = Math.floor(Date.now() / 1000) + SESSION_TTL_SECONDS;
  const payload = `admin.${exp}`;
  const sig = await hmacSignHex(payload);
  return `${payload}.${sig}`;
}

export async function verifySignedAdminSessionToken(
  token: string | undefined | null
): Promise<boolean> {
  if (!token) return false;
  const parts = token.split(".");
  if (parts.length !== 3 || parts[0] !== "admin") return false;
  const exp = Number(parts[1]);
  if (!Number.isFinite(exp) || exp < Math.floor(Date.now() / 1000)) return false;

  const expectedSig = await hmacSignHex(`admin.${parts[1]}`);
  return timingSafeStringEqual(parts[2], expectedSig);
}

export async function setAdminSessionCookie(): Promise<void> {
  const token = await createSignedAdminSessionToken();
  const store = await cookies();
  store.set(ADMIN_COOKIE_NAME, token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: SESSION_TTL_SECONDS,
  });
}

export async function clearAdminSessionCookie(): Promise<void> {
  const store = await cookies();
  store.delete(ADMIN_COOKIE_NAME);
}

export async function hasValidAdminSessionCookie(): Promise<boolean> {
  try {
    const store = await cookies();
    const val = store.get(ADMIN_COOKIE_NAME)?.value;
    return await verifySignedAdminSessionToken(val);
  } catch {
    return false;
  }
}

export async function verifyAdminRequest(req: NextRequest): Promise<boolean> {
  // 1. Check signed HttpOnly cookie first
  const cookieVal = req.cookies.get(ADMIN_COOKIE_NAME)?.value;
  if (cookieVal && (await verifySignedAdminSessionToken(cookieVal))) {
    return true;
  }

  // 2. Check explicit header / query token for CLI / cron callers
  const adminToken =
    req.headers.get("x-admin-token") ||
    req.nextUrl.searchParams.get("token") ||
    req.nextUrl.searchParams.get("admin_token");
  const expectedAdminToken = process.env.ADMIN_TOKEN || "lockapp-admin-token-2026";
  if (adminToken && timingSafeStringEqual(adminToken, expectedAdminToken)) {
    return true;
  }

  const appSecret = req.headers.get("x-app-secret");
  const expectedSecret = process.env.APP_SECRET || "lockapp-secret-2026";
  if (appSecret && timingSafeStringEqual(appSecret, expectedSecret)) {
    return true;
  }

  return false;
}
