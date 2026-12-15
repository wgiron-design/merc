import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { cloudflare } from "@cloudflare/vite-plugin";

const isCloudflareBuild = process.env.CLOUDFLARE_VITE_FORCE_BUILD_OUTPUT === "true";

export default defineConfig({
  plugins: [react(), tailwindcss(), ...(isCloudflareBuild ? [cloudflare()] : [])],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
