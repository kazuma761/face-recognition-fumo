// Settings for the Playwright flows: process env first, then the repo's .env (git-ignored).
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const FRONTEND = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const REPO = path.resolve(FRONTEND, "..");

function dotenv(): Record<string, string> {
  const f = path.join(REPO, ".env");
  if (!existsSync(f)) return {};
  const out: Record<string, string> = {};
  for (const line of readFileSync(f, "utf8").split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
    if (m) out[m[1]] = m[2].replace(/^["']|["']$/g, "");
  }
  return out;
}

const file = dotenv();
export function env(key: string, fallback?: string): string {
  const v = process.env[key] ?? file[key] ?? fallback;
  if (v === undefined) throw new Error(`${key} is not set (environment or ${path.join(REPO, ".env")})`);
  return v;
}

/** The backend venv's python: FACEATTEND_PYTHON, else venv-cpu in the repo (Linux layout), else the Windows dev venv. */
export function python(): string {
  const cands = [
    process.env.FACEATTEND_PYTHON,
    path.join(REPO, "venv-cpu", "bin", "python"),
    path.join(REPO, "venv-cpu", "Scripts", "python.exe"),
    path.join(homedir(), ".faceattend-dev", "venv-cpu", "Scripts", "python.exe"),
  ].filter(Boolean) as string[];
  return cands.find((p) => existsSync(p)) ?? "python3";
}

export const SIM_PATH = env("E2E_SIM_PATH", "sim9");
export const PID_FILE = path.join(FRONTEND, "test-results", "e2e-sim.pid");
