import { bindings, defineConfig } from "@cloudflare/config/public";
import * as entrypoint from "./worker/index.ts" with { type: "cf-worker" };

export default defineConfig({
  worker: {
    name: "merc-frontend",
    entrypoint,
    compatibilityDate: "2026-12-14",
    assets: {
      notFoundHandling: "single-page-application",
      runWorkerFirst: ["/api/*"],
    },
    observability: {
      enabled: true,
      logs: { enabled: true },
      traces: { enabled: true },
    },
    env: {
      ASSETS: bindings.assets(),
      BACKEND_ORIGIN: bindings.text(
        process.env.MERC_BACKEND_ORIGIN || "https://merc-backend.onrender.com",
      ),
    },
  },
});
