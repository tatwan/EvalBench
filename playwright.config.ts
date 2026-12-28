import { defineConfig } from "@playwright/test";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

// The database, the key file and everything else the tests write. The workers get the same folder from here.
const dir = (process.env.EVALBENCH_TEST_DIR ??= mkdtempSync(path.join(tmpdir(), "evalbench-browser-")));
const python = existsSync(".venv/bin/python") ? ".venv/bin/python" : "python3";
// EVALBENCH_TEST_SLOT=1 uses other ports, so two parts of the suite can run next to each other:
//   npx playwright test --project=chromium
//   EVALBENCH_TEST_SLOT=1 npx playwright test --project=chromium-alone --no-deps
// EVALBENCH_TEST_BROWSERS=firefox,webkit runs the same tests there.
const browsers = (process.env.EVALBENCH_TEST_BROWSERS ?? "chromium").split(",") as ("chromium" | "firefox" | "webkit")[];
const slot = Number(process.env.EVALBENCH_TEST_SLOT ?? 0);
const API = 8011 + slot, OLLAMA = 11999 - slot, PAGE = 5183 + slot;

const server = {
  DATABASE_URL: `sqlite:///${path.join(dir, "app.db")}`,
  EVALBENCH_SECRET_KEY_FILE: path.join(dir, "key"),
  OLLAMA_HOST: `http://127.0.0.1:${OLLAMA}`,
  HF_HUB_OFFLINE: "1",
  TRANSFORMERS_OFFLINE: "1",
};

export default defineConfig({
  testDir: "tests/browser",
  outputDir: `node_modules/.cache/browser-tests${slot || ""}`, // written after the clean-up, so not in the folder above
  globalTeardown: "./tests/browser/clean-up.ts",
  fullyParallel: true,
  workers: 6,
  timeout: 30_000,
  expect: { timeout: 7_000 },
  reporter: "list",
  use: { baseURL: `http://localhost:${PAGE}`, viewport: { width: 1440, height: 900 }, colorScheme: "light" },
  // All tests share one database and one fake Ollama. A test marked @alone changes what others would notice.
  projects: browsers.flatMap((name) => [
    { name, grepInvert: /@alone/, use: { browserName: name } },
    { name: `${name}-alone`, grep: /@alone/, workers: 1, dependencies: [name], use: { browserName: name } },
  ]),
  webServer: [
    { command: `${python} -m tests.browser.fake_ollama ${OLLAMA}`, url: `http://127.0.0.1:${OLLAMA}/api/tags`, env: server },
    {
      command: `${python} -m tests.browser.seed && ${python} -m uvicorn backend.main:app --port ${API}`,
      url: `http://localhost:${API}/api/models`, env: server, timeout: 120_000,
    },
    {
      command: `npx vite --port ${PAGE} --strictPort --force`, url: `http://localhost:${PAGE}`,
      env: { EVALBENCH_API: `http://localhost:${API}`, EVALBENCH_VITE_CACHE: `node_modules/.vite-tests${slot || ""}` },
    },
  ],
});
