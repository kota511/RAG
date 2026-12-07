import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The API paths the FastAPI server answers. In development (npm run dev) Vite sends
// them on to the server, so the page and the API share one address, as in production.
const API_PATHS = ["/auth", "/account", "/documents", "/answers", "/chat", "/chunks", "/quiz", "/review", "/due", "/history", "/progress", "/privacy", "/terms", "/health", "/modules", "/calibration", "/search", "/semantic-search"];
const apiTarget = process.env.API_URL ?? "http://localhost:8765";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // FastAPI serves this folder (app/main.py). It is built, not stored in git.
    outDir: "../app/static/dist",
    emptyOutDir: true,
  },
  server: {
    proxy: Object.fromEntries(API_PATHS.map((path) => [path, { target: apiTarget }])),
  },
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    testTimeout: 20000,
  },
});
