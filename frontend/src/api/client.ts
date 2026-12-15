import { useMercStore } from "../store/useMercStore";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").trim().replace(/\/+$/, "");

function resolveApiUrl(path: string): string {
  if (!API_BASE || /^https?:\/\//i.test(path)) return path;
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export const MERC_SESSION_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? `SES-${crypto.randomUUID().slice(0, 12)}`
    : `SES-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

let refreshPromise: Promise<string | null> | null = null;

async function refreshDemoToken(): Promise<string | null> {
  if (!refreshPromise) {
    const username = useMercStore.getState().user?.username || "analista.mides";
    refreshPromise = fetch(resolveApiUrl("/api/auth/demo-switch"), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-MERC-Session-Id": MERC_SESSION_ID,
      },
      body: JSON.stringify({ username }),
    })
      .then(async (r) => {
        if (!r.ok) {
          useMercStore.getState().setAuth(null, null);
          return null;
        }
        const data = (await r.json()) as { access_token: string; user: any };
        useMercStore.getState().setAuth(data.access_token, data.user);
        return data.access_token;
      })
      .catch(() => {
        useMercStore.getState().setAuth(null, null);
        return null;
      })
      .finally(() => {
        refreshPromise = null;
      });
  }
  return refreshPromise;
}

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

async function fetchWithAutoRefresh(path: string, init?: RequestInit): Promise<Response> {
  const url = resolveApiUrl(path);
  let resp = await fetch(url, { ...init, headers: buildHeaders(init) });
  if (resp.status === 401 && !path.startsWith("/api/auth/")) {
    const newToken = await refreshDemoToken();
    if (newToken) {
      resp = await fetch(url, { ...init, headers: buildHeaders(init, newToken) });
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
  const resp = await fetchWithAutoRefresh(path, init);
  return resp.json() as Promise<T>;
}

export async function apiDownload(path: string, filename: string, init?: RequestInit): Promise<void> {
  const resp = await fetchWithAutoRefresh(path, init);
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
