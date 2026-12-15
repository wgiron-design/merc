interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> };
  BACKEND_ORIGIN?: string;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname.startsWith("/api/")) {
      const backend = (env.BACKEND_ORIGIN || "").trim().replace(/\/+$/, "");
      if (!backend) {
        return Response.json(
          { detail: "BACKEND_ORIGIN no configurado en el Worker de Cloudflare." },
          { status: 503 },
        );
      }

      const targetUrl = `${backend}${url.pathname}${url.search}`;
      const headers = new Headers(request.headers);
      headers.delete("host");
      headers.set("X-Forwarded-Host", url.host);

      const method = request.method.toUpperCase();
      const hasBody = method !== "GET" && method !== "HEAD";

      return fetch(targetUrl, {
        method,
        headers,
        body: hasBody ? request.body : undefined,
        redirect: "manual",
      });
    }

    return env.ASSETS.fetch(request);
  },
};
