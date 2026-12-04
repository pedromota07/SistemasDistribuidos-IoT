import { defineConfig, devices } from "@playwright/test";

// Executado por scripts/validar_interface.py contra o ambiente de prova (API + Nginx temporários).
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 30_000 },
  reporter: [["list"]],
  use: {
    baseURL: process.env.URL_INTERFACE ?? "http://127.0.0.1:8090",
    trace: "off",
    screenshot: "only-on-failure",
    locale: "pt-BR",
    timezoneId: "America/Sao_Paulo",
  },
  // Câmera simulada pelo Chromium (padrão de teste sintético): a captura é automatizada sem webcam física.
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], launchOptions: {
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  } } }],
});
