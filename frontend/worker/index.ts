interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> };
  BACKEND_ORIGIN?: string;
}

function withSecurityHeaders(resp: Response, isApi: boolean): Response {
  const headers = new Headers(resp.headers);
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("X-Frame-Options", "DENY");
  headers.set("Referrer-Policy", "no-referrer");
  if (isApi) {
    headers.set("Cache-Control", "no-store");
  }
  return new Response(resp.body, {
    status: resp.status,
    statusText: resp.statusText,
    headers,
  });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname.startsWith("/api/")) {
      if (url.pathname === "/api/auth/demo-switch" || url.pathname === "/api/auth/demo-users") {
        return withSecurityHeaders(
          Response.json(
            { detail: "Acceso demo deshabilitado. Inicie sesión con usuario y contraseña." },
            { status: 403 },
          ),
          true,
        );
      }

      const backend = (env.BACKEND_ORIGIN || "").trim().replace(/\/+$/, "");
      if (!backend) {
        return withSecurityHeaders(
          Response.json(
            { detail: "BACKEND_ORIGIN no configurado en el Worker de Cloudflare." },
            { status: 503 },
          ),
          true,
        );
      }

      const targetUrl = `${backend}${url.pathname}${url.search}`;
      const headers = new Headers(request.headers);
      headers.delete("host");
      headers.set("X-Forwarded-Host", url.host);
      const cfIp = request.headers.get("CF-Connecting-IP");
      if (cfIp) {
        headers.set("X-Forwarded-For", cfIp);
      }

      const method = request.method.toUpperCase();
      const hasBody = method !== "GET" && method !== "HEAD";

      const upstream = await fetch(targetUrl, {
        method,
        headers,
        body: hasBody ? request.body : undefined,
        redirect: "manual",
      });
      return withSecurityHeaders(upstream, true);
    }

    const assetResp = await env.ASSETS.fetch(request);
    return withSecurityHeaders(assetResp, false);
  },
};
