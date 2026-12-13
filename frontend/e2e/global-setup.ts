// Before the flows: make the enrollment photos and start a simulated camera stream of our own
// (sim9 by default) that loops bench/clips/sim_main.mp4. Needs the stack running:
// Postgres, Redis, MediaMTX, the API on :8091 and the engine.
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync, openSync, writeFileSync } from "node:fs";
import path from "node:path";
import { env, FRONTEND, PID_FILE, python, REPO, SIM_PATH } from "./env";

export default async function globalSetup() {
  const py = python();
  execFileSync(py, [path.join(REPO, "bench", "e2e_faces.py"), "--person", env("E2E_PERSON", "2")], { stdio: "inherit", cwd: REPO });
  const n = SIM_PATH.replace(/^sim/, "");
  mkdirSync(path.join(FRONTEND, "test-results"), { recursive: true });
  const log = openSync(path.join(FRONTEND, "test-results", "e2e-sim.log"), "w");
  const child = spawn(py, [path.join(REPO, "bench", "sim_cameras.py"), "--first", n, "--count", "1"], {
    cwd: REPO, stdio: ["ignore", log, log], detached: process.platform !== "win32",
  });
  writeFileSync(PID_FILE, String(child.pid));
  child.unref();
  // give the publisher a moment to connect to MediaMTX
  await new Promise((r) => setTimeout(r, 4000));
}
