import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Where the service listens on this machine. The dev server passes /v1 and /health on to
// it, so the browser talks to ONE origin (http://127.0.0.1:8650). That matters twice:
// the refresh cookie is sent without any cross-site setting, and the service only accepts
// a refresh or a sign-out from the one origin it was told about (PROOFLAYER_CLOUD_CORS_ORIGIN,
// by default exactly this one). Open the page as 127.0.0.1, not as "localhost".
const SERVICE = process.env.PROOFLAYER_WEB_SERVICE ?? "http://127.0.0.1:8641";
const proxy = { "/v1": SERVICE, "/health": SERVICE };

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 8650, strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: 8650, strictPort: true, proxy },
  build: { sourcemap: false },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
});
