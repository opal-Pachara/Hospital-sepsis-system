// =============================================================================
// Auth Session Utilities (REQ-01: 8-Hour Shift Expiry & 401 Interceptor)
// =============================================================================

import { useRTSASStore } from '../store/useRTSASStore';
import { showToast } from '../components/common/Toast';

export const TOKEN_STORAGE_KEY = 'rtsas_token';
export const SHIFT_WARNING_BEFORE_MS = 5 * 60 * 1000; // 5 minutes before 8-hour shift expiry

/**
 * Decodes the `exp` claim (in milliseconds) from a standard JWT string without requiring the signing secret.
 * Returns null if the token is missing, malformed, or lacks a numeric `exp`.
 */
export function parseJwtExpMs(token: string | null | undefined): number | null {
  if (!token || typeof token !== 'string') return null;
  const parts = token.split('.');
  if (parts.length < 2) return null;

  try {
    const base64Url = parts[1];
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
    const padded = base64.padEnd(base64.length + ((4 - (base64.length % 4)) % 4), '=');
    const jsonStr =
      typeof atob === 'function'
        ? atob(padded)
        : Buffer.from(padded, 'base64').toString('utf-8');
    const payload = JSON.parse(jsonStr) as { exp?: unknown };
    if (typeof payload.exp === 'number' && Number.isFinite(payload.exp)) {
      return payload.exp * 1000;
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Returns milliseconds remaining until JWT expiration, or null if token has no valid `exp`.
 */
export function getRemainingSessionMs(
  token: string | null | undefined,
  nowMs: number = Date.now()
): number | null {
  const expMs = parseJwtExpMs(token);
  if (expMs === null) return null;
  return expMs - nowMs;
}

/**
 * Wrapper around `fetch` for authenticated endpoints.
 * Automatically attaches `Authorization: Bearer <token>` and handles `401 Unauthorized`
 * by forcing immediate logout (PDPA HN mask) + prompting re-login.
 */
export async function authFetch(
  input: RequestInfo | URL,
  init: RequestInit = {}
): Promise<Response> {
  const token =
    typeof localStorage !== 'undefined' ? localStorage.getItem(TOKEN_STORAGE_KEY) : null;
  const headers = new Headers(init.headers || {});
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const res = await fetch(input, { ...init, headers });

  if (res.status === 401) {
    const store = useRTSASStore.getState();
    if (store.isAuthenticated || token) {
      store.logoutUser('token_expired');
      store.openModal('auth', { defaultMode: 'login' });
      showToast('เซสชันหมดอายุ (401) กรุณาเข้าสู่ระบบใหม่อีกครั้ง', 'warning', 6000);
    }
  }

  return res;
}
