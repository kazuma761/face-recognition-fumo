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

## Next
1. Frontend `frontend/src`: layout + all pages (Overview with WHEP grid + overlay canvas + feed + chart,
   Cameras + camera page with ROI editor, Employees list/new/edit/detail/import, Unknown faces, Attendance,
   Events, Settings tabs). Playwright: 3 flows (spec "End to end").
2. bench/gates/*.py (enroll_latency G7, camera_live G8, single_engine G10), GATES.md, prod_db.sha256 note.
3. bench/loadtest.py (ramp N = 1,2,4,5,6,8; knee; bench/results/summary.json) - CPU here, GPU on the 4080 box.
4. REPORT.md (## Results, ## Load ramp, ## CPU vs GPU, ## Targets, ## Limits), README.md.
5. GPU engine run on the laptop (venv-gpu, GTX 1650) as a smoke test of the GPU layout.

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
