# Build progress

Spec: "Face recognition attendance system: build prompt" (PDF, Dec 14 2026).
The project lives at the repo root (clone it as `faceattend/`, next to `extracted/`).
Keep this file current: an automatic resume reads it to know where to continue.

## Done
- [x] Phase 1: repo layout, requirements (base / cpu / gpu / dev), .env.example, docker-compose (pgvector pg16,
      redis 7, MediaMTX), mediamtx.yml, Alembic 0001 (schema, HNSW, 4 notify triggers, settings defaults),
      auth (Argon2, JWT cookie, 5/min login limit, admin/viewer), create-admin CLI
- [x] Phase 2: facecore (device: CPU/GPU, exit 2, no silent fallback; SCRFD/YuNet; align; quality; ArcFace;
      model downloader; selfcheck). G3, G4, G5 pass on the laptop (GTX 1650 for G4)
- [x] Phase 3: employees + enrollment API (checks, same-person, duplicate, search by photo, CSV+ZIP import)
- [x] Phase 4 (API side): cameras CRUD + test + snapshot, MediaMTX control API sync, media-auth, /ws/live
- [x] Phase 5/6 engine: tracker (Hungarian + motion prediction), scheduler (round robin, caps, shedding), gallery
      (LISTEN/NOTIFY + resync), decision, attendance (night shift, late, duplicates, manual), unknown clusters,
      outputs (events, snapshots, feed, labels, auto-enrich), CPU layout (camera_worker + recognizer),
      GPU layout (decoders -> shared memory -> gpu_infer), supervisor (lock 7001, hot add/remove, heartbeat)
- [x] Tests: 48 pass (unit + DB integration + API with real models): `cd backend && <venv-cpu python> -m pytest -q`
- [x] Simulator: bench/make_clip.py, bench/sim_cameras.py (+ .sh for ffmpeg), bench/dev/seed_sim.py, bench/eval_sim.py
- [x] Local end-to-end run (CPU engine, 2 simulated cameras through MediaMTX): see "Measured" below
- [x] G15 clean (no literal credential URLs; use app.security.with_credentials)

- [x] Phase 7 frontend: every page (Overview with WebRTC grid + overlay + feed + chart; Cameras + camera page with
      ROI editor and health; Employees list / form / face capture (upload, webcam, live crops) / detail / import;
      Unknown faces; Attendance; Events; Settings tabs). Error boundary per page.
- [x] Playwright (frontend/e2e): the 3 flows of the spec pass (G9) with the installed Edge on Windows
- [x] Gate scripts: bench/gates/enroll_latency.py (G7), camera_live.py (G8), single_engine.py (G10) all pass here
- [x] bench/loadtest.py (ramp, knee, summary.json); GATES.md (status per machine); README.md
- [x] Fixes found by the e2e run: numpy/OpenBLAS committed ~350 MB per process on Windows (workers crashed with
      "Insufficient memory"); BLAS threads now 1 in every package __init__. fakeredis on Windows never delivered
      pub/sub (fixed in bench/dev/dev_services.py). Engine children exit when the supervisor dies (engine/watchdog.py).

## Next
1. Load ramps still to land on main (laptop, 3 min per step). At 02:48 the earlier session queued them in the
   background, one after another: CPU shift_change N=5, CPU N=5 on 4 and on 8 logical CPUs, the GPU ramp,
   CPU N=10,12,16 (`--tag beyond8`). Their JSON stays in that session's working copy, not on main. If
   `bench/results/ramp_gpu.json` etc. are not on main, re-run them (commands in README "Load ramp"),
   commit the JSON and summary.json. G12 needs the 'gpu' key in summary.json.
2. The GPU layout has never run live: the GPU ramp is its first run. The per-camera dropped-frame
   accounting in engine/gpu_infer.py + supervisor.py (committed untested) must be checked there.
3. `bench/camera_recovery.py` with a CPU engine running (target <= 15 s; the spec's backoff 1,2,5,10 s plus
   MediaMTX's 5 s source retry may exceed it after long outages: report it, do not change the backoff).
4. Run `python -m facecore.selfcheck --device cpu` and `--device gpu`, save to bench/results/selfcheck_*.txt.
5. REPORT.md: fill the <!-- ... --> placeholders (RECOVERY, MODELS, RAMP_TABLES from
   `python bench/report_tables.py`, CPUGPU, TARGETS); every number measured or marked as an estimate.
   Re-run pytest (backend/tests) and the G13/G15 checks, then push.
6. On the test box only: G4 on the 4080, G11 (real clips + a person reviews bench/gt), full 10-minute ramps,
   G14 (hash recorded on the server), 24 h RAM run.

## Coordination (read this if you are the automatic resume run)
- The earlier session may still be working. Check `git log -1 --format=%cI origin/main` after pulling: if the
  last commit is less than 20 minutes old, that session is active and owns everything under "Next". Do not
  edit REPORT.md, GATES.md or PROGRESS.md and do not start an engine or a ramp: check again every 10 minutes,
  for up to an hour, and carry on only once main has been quiet for 20 minutes.
- Its dev stack may be running: Postgres 127.0.0.1:5433, Redis 6379, API 8091, MediaMTX 8554/8889/9997,
  Vite 5173. If those ports answer, reuse them; never start second copies or stop processes you did not start.
- Only one engine can run (G10). A load ramp is running while `bench/results/ramp_*_run.log` grows; its last
  line is LOADTEST_DONE.
- Always `git pull --rebase` before pushing.

## Dev setup on this Windows laptop (no Docker)
- Paths: the session folder is very long, so Windows hits MAX_PATH loading DLLs. The venvs live at
  `%USERPROFILE%\.faceattend-dev\venv-cpu` and `venv-gpu` (short paths).
- Postgres 16 + pgvector: `python bench/dev/dev_services.py postgres` (copies the pgserver wheel's Postgres to
  `%USERPROFILE%\.faceattend-dev\pg`, 127.0.0.1:5433; adds time zone data from Python's tzdata).
  pgcrypto is not in that bundle; the migration tolerates it.
- Redis: `python bench/dev/dev_services.py redis` (fakeredis TCP server on 6379).
- MediaMTX: v1.22.1 Windows binary in `%USERPROFILE%\.faceattend-dev\mediamtx` (sha256 checked);
  run `mediamtx.exe mediamtx.yml` from the repo root.
- API: `cd backend && python -m uvicorn app.main:app --port 8091`; engine: `cd backend && python -m engine --device cpu`
- Admin for local runs: admin@local, password in `%USERPROFILE%\.faceattend-dev\admin_password.txt` (not in git).
- Simulated cameras: `python bench/make_clip.py` once, `python bench/sim_cameras.py --count 2`,
  `ADMIN_PASSWORD=... python bench/dev/seed_sim.py --email admin@local`.
- Models: `python -m facecore.models download` -> `%USERPROFILE%\.insightface\models\<pack>\` (also on the 4080 box).

## Measured on the dev laptop (Ryzen 5 5600H, 6 cores; GTX 1650 4 GB)
- CPU EP at 640: det_10g 96 ms, det_2.5g 34 ms, det_500m 15 ms, YuNet 17 ms; w600k_r50 43 ms/face, w600k_mbf 6.5 ms/face.
- CUDA EP (GTX 1650, cuDNN 9.10): det_10g 25 ms, det_2.5g 13.5 ms; w600k_r50 10.3 ms/face (6 faces 36 ms).
- CPU engine, 2 simulated cameras (synthetic clip, identical source photos -> scores ~0.98, NOT an accuracy result):
  16/16 passes one event each, 8/8 known identified, 8/8 unknown, 0 false accepts, time to ID p50 0.41 s / p95 0.43 s,
  engine CPU ~0.33 cores, det_500m on 720p sub ~27 ms/frame.

## Known issues / notes
- insightface 0.7.3 has no Windows wheel; facecore uses a vendored copy of SCRFD/ArcFace pre/post-processing there
  (same ONNX files). On Linux requirements install insightface and facecore uses its classes with `session=`.
- cuDNN must be pinned to nvidia-cudnn-cu12==9.10.2.21 (9.29 fails with CUDNN_BACKEND_API_FAILED on the 1650).
- GPU ramp on the GTX 1650 (bench/results/ramp_gpu.json): from N=2 the newest camera never reported 'live', and from N=6 drops reached 19-40%; knee recorded as 2. Not yet diagnosed: check the decoder for the last camera and the new per-camera drop accounting (engine/gpu_infer.py). Time to first ID itself was 0.14-0.23 s p95.
