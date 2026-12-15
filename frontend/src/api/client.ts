import { useMercStore } from "../store/useMercStore";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").trim().replace(/\/+$/, "");

export function resolveApiUrl(path: string): string {
  if (!API_BASE || /^https?:\/\//i.test(path)) return path;
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export const MERC_SESSION_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? `SES-${crypto.randomUUID().slice(0, 12)}`
    : `SES-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

function buildHeaders(init?: RequestInit, tokenOverride?: string | null): Headers {
  const token = tokenOverride !== undefined ? tokenOverride : useMercStore.getState().token;
  const headers = new Headers(init?.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  headers.set("X-MERC-Session-Id", MERC_SESSION_ID);
  if (init?.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  return headers;
}

async function fetchWithAuthGuard(path: string, init?: RequestInit): Promise<Response> {
  const url = resolveApiUrl(path);
  const resp = await fetch(url, { ...init, headers: buildHeaders(init) });
  if (resp.status === 401 && path !== "/api/auth/login") {
    const state = useMercStore.getState();
    if (state.token) {
      state.logout();
      state.showToast("Sesión expirada o no autorizada. Inicie sesión nuevamente.", "warn");
    }
  }
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      msg = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail || err);
    } catch {
      msg = await resp.text();
    }
    throw new Error(msg);
  }
  return resp;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetchWithAuthGuard(path, init);
  return resp.json() as Promise<T>;
}

export async function apiDownload(path: string, filename: string, init?: RequestInit): Promise<void> {
  const resp = await fetchWithAuthGuard(path, init);
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => {
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }, 300);
}
