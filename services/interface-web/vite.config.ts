/// <reference types="vitest" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Em desenvolvimento, o Vite encaminha as rotas da API para a mesma origem (a API não usa CORS).
const alvoApi = process.env.ALVO_API ?? "http://127.0.0.1:8000";
const rotasApi = ["/api", "/autenticacao", "/usuarios", "/health", "/docs", "/openapi.json"];

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: Object.fromEntries(rotasApi.map((rota) => [rota, { target: alvoApi, changeOrigin: false }])),
  },
  build: { sourcemap: false, chunkSizeWarningLimit: 1200 },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./testes/preparacao.ts"],
    include: ["testes/**/*.test.{ts,tsx}"],
  },
});
